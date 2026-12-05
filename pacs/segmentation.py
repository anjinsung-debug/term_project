"""AI 폐 영역 분할 (담당: 안진성, Issue #65, 노션 설계 문서 5-1).

- 사전학습 모델 torchxrayvision chestx_det.PSPNet으로 흉부 X-ray의 해부 구조를 분할하고,
  그중 왼쪽·오른쪽 폐만 쓴다. 추가 학습은 하지 않는다. 진단이 아니라 해부 구조 구분이다.
- 영상마다 한 번만 추론해 마스크 파일(results/{영상ID}/ai_{모델버전}.png)과 ai_results 기록으로 저장하고,
  다음부터는 저장된 결과를 보여준다. 서버(RAM 2GB)에서 모델이 최대 약 960MB를 쓰기 때문이다.
- 파일을 먼저 쓰고 기록을 남긴다. 기록 저장이 실패하면 파일을 지운다 (processing.save와 같은 순서).
- 케이스를 볼 수 있는 사람은 누구나 실행하고 볼 수 있다. 영상 자체의 결과라 블라인드 규칙과 상관없다.
"""
import functools
import io
import threading
import time
from datetime import datetime, timezone

import cv2
import numpy as np
from PIL import Image

from pacs import firebase_app, viewer
from pacs.cases import get_case, load_image, data_dir

MODEL = "torchxrayvision chestx_det.PSPNet"
MODEL_VERSION = "pspnet4"  # 가중치 pspnet_chestxray_best_model_4.pth. 모델을 바꾸면 버전을 바꿔 새 기록을 만든다
MODEL_SOURCE = (
    "TorchXRayVision (Cohen et al., MIDL 2022, https://github.com/mlmed/torchxrayvision), "
    "ChestX-Det 데이터로 학습된 가중치 (Lian et al., IEEE TMI 2021)"
)
INPUT_SIZE = 512  # 모델 입력 크기 (512×512)
LUNGS = ("Left Lung", "Right Lung")  # 환자 기준 왼쪽·오른쪽. 영상에서는 왼쪽 폐가 오른편에 보인다
MASK_VALUES = {"left": 128, "right": 255}  # 마스크 파일에 저장하는 값 (나머지는 0)

# ponytail: 서버 RAM 2GB라 추론은 한 번에 하나만. 메모리가 넉넉해지면 없앤다.
_lock = threading.Lock()


class SegmentationError(Exception):
    """사용자에게 그대로 보여줄 수 있는 AI 분할 실패."""


@functools.lru_cache(maxsize=1)
def _model():
    """모델을 한 번만 불러온다 (서버에서 약 24초). 가중치가 없으면 torchxrayvision이 처음에 내려받는다."""
    try:
        import torchxrayvision as xrv
    except ImportError as e:
        raise SegmentationError(
            "AI 모델 라이브러리(torch, torchxrayvision)가 설치되지 않았습니다. README 'AI 모델'을 확인해 주세요."
        ) from e
    model = xrv.baseline_models.chestx_det.PSPNet()
    model.eval()
    return model


def preprocess(gray):
    """흑백 uint8 영상을 모델 입력으로 바꾼다: 512×512, 밝기 -1024~1024 (torchxrayvision의 normalize와 같은 식)."""
    small = cv2.resize(gray, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
    return small / 255.0 * 2048.0 - 1024.0


def _predict(gray):
    """모델 추론. (구조별 점수 [구조 수, 512, 512], 구조 이름 목록)을 돌려준다. 점수가 0보다 크면 그 구조다."""
    import torch

    model = _model()
    with torch.no_grad():
        scores = model(torch.from_numpy(preprocess(gray))[None, None])[0].numpy()
    return scores, list(model.targets)


def lung_masks(scores, targets, shape):
    """모델 점수에서 왼쪽·오른쪽 폐 마스크(원본 크기, bool)를 만든다."""
    height, width = shape
    out = []
    for name in LUNGS:
        m = (scores[targets.index(name)] > 0).astype(np.uint8)
        out.append(cv2.resize(m, (width, height), interpolation=cv2.INTER_NEAREST).astype(bool))
    return tuple(out)


def stats(left, right):
    """폐가 영상에서 차지하는 비율 (0~1). 비율이 너무 작으면 모델이 폐를 제대로 못 찾은 것이다."""
    total = left.size
    return {
        "lung_ratio": round(float((left | right).sum()) / total, 4),
        "left_ratio": round(float(left.sum()) / total, 4),
        "right_ratio": round(float(right.sum()) / total, 4),
    }


def roi_in_lung(mask, roi):
    """ROI 픽셀 중 폐 마스크 안에 든 비율 (0~1). ROI가 없으면 None. 참고 정보이며 판정에는 쓰지 않는다."""
    if roi is None:
        return None
    box = mask[roi["y"]:roi["y"] + roi["h"], roi["x"]:roi["x"] + roi["w"]]
    return round(float(box.mean()), 4) if box.size else None


def roi_in_lung_pair(left, right, roi_a, roi_b):
    """중재 화면 참고 표용: 두 검토자 ROI가 폐 안에 든 비율과 차이 (B - A). 판정에는 쓰지 않는다 (Issue #67).

    ROI가 없으면 그 칸은 None, 둘 중 하나라도 없으면 차이도 None이다.
    """
    lung = left | right
    a, b = roi_in_lung(lung, roi_a), roi_in_lung(lung, roi_b)
    return {"a": a, "b": b, "diff": None if a is None or b is None else round(b - a, 4)}


def matches(result, image_id, shape):
    """저장된 분할 결과가 지금 보고 있는 영상(같은 영상 ID, 같은 크기)의 것인지. 영상을 다시 올렸으면 다를 수 있다."""
    return result is not None and result.get("image_id") == image_id and result["left"].shape == tuple(shape)


def encode_mask(left, right):
    m = np.zeros(left.shape, dtype=np.uint8)
    m[left] = MASK_VALUES["left"]
    m[right] = MASK_VALUES["right"]
    buf = io.BytesIO()
    Image.fromarray(m).save(buf, format="PNG")
    return buf.getvalue()


def decode_mask(data):
    m = np.asarray(Image.open(io.BytesIO(data)))
    return m == MASK_VALUES["left"], m == MASK_VALUES["right"]


LUNG_COLORS = ((255, 140, 0), (77, 163, 255))  # 케이스 상세: 왼쪽 폐 주황, 오른쪽 폐 하늘색
# 중재 화면은 A ROI(빨강)·B ROI(#4da3ff)와 겹치지 않게 두 폐를 노란색 하나로 그린다 (Issue #67)
ARBITRATION_LUNG_COLORS = ((255, 215, 0), (255, 215, 0))


def overlay(gray, left, right, colors=LUNG_COLORS):
    """원본 위에 폐 윤곽선을 그린 컬러 영상. colors는 (왼쪽 폐 색, 오른쪽 폐 색) RGB."""
    rgb = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    thickness = max(2, round(max(gray.shape) / 300))
    for mask, color in zip((left, right), colors):
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(rgb, contours, -1, color, thickness)
    return rgb


def _paths(image_id):
    doc_id = f"{image_id}_{MODEL_VERSION}"
    return doc_id, f"results/{image_id}/ai_{MODEL_VERSION}.png"


def get_result(user, case_id):
    """케이스의 검토 대상 영상에 저장된 분할 결과. 없으면 None. 있으면 기록에 left·right 마스크를 붙여 돌려준다."""
    case = get_case(user, case_id)  # 볼 수 있는 케이스인지 확인
    doc_id, rel_path = _paths(case["target_image_id"])
    doc = firebase_app.db().collection("ai_results").document(doc_id).get()
    path = data_dir() / rel_path
    if not doc.exists or not path.exists():
        return None
    result = {"id": doc_id, **doc.to_dict()}
    result["left"], result["right"] = decode_mask(path.read_bytes())
    return result


def run(user, case_id):
    """검토 대상 영상의 폐를 분할하고 저장한다. (기록, 새로 만들었는지)를 돌려준다. 이미 있으면 다시 추론하지 않는다."""
    case = get_case(user, case_id)
    image = load_image(user, case["target_image_id"])
    if image["bytes"] is None:
        raise SegmentationError("이 컴퓨터에 원본 영상 파일이 없어 AI 분할을 할 수 없습니다.")
    doc_id, rel_path = _paths(image["id"])
    ref = firebase_app.db().collection("ai_results").document(doc_id)
    file_path = data_dir() / rel_path
    existing = ref.get()
    if existing.exists and file_path.exists():
        return {"id": doc_id, **existing.to_dict()}, False

    gray = viewer.to_gray(image["bytes"])
    with _lock:
        start = time.monotonic()
        try:
            scores, targets = _predict(gray)
        except SegmentationError:
            raise
        except Exception as e:  # 메모리 부족 등. 화면이 멈추지 않게 이유를 안내한다
            raise SegmentationError(f"AI 분할을 실행하지 못했습니다 ({type(e).__name__}). 잠시 후 다시 시도해 주세요.") from e
        duration = round(time.monotonic() - start, 1)
    left, right = lung_masks(scores, targets, gray.shape)
    record = {
        "case_id": case_id,
        "image_id": image["id"],
        "task": "lung_segmentation",
        "model": MODEL,
        "model_version": MODEL_VERSION,
        "model_source": MODEL_SOURCE,
        "mask_path": rel_path,
        "stats": stats(left, right),
        "status": "saved",
        "executed_by": user["uid"],
        "executed_at": datetime.now(timezone.utc),
        "duration_s": duration,
    }
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(encode_mask(left, right))
    except OSError as e:
        raise SegmentationError("AI 분할 결과 파일을 저장하지 못했습니다. 저장 폴더를 확인해 주세요.") from e
    try:
        ref.set(record)
    except Exception as e:
        file_path.unlink(missing_ok=True)  # 기록 없이 파일만 남지 않게
        raise SegmentationError("AI 분할 기록을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.") from e
    return {"id": doc_id, **record}, True
