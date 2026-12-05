"""AI 폐 영역 분할 (pacs/segmentation.py). 실제 모델 대신 가짜 점수를 넣어 후처리·저장 규칙을 확인한다."""
import numpy as np
import pytest

from pacs import cases, segmentation
from pacs.cases import CaseError
from tests.test_processing import ORIGINAL, REV_A, REV_OTHER, MANAGER, FakeDb, png

TARGETS = ["Left Clavicle", "Left Lung", "Right Lung", "Heart"]


def fake_scores(left_box, right_box):
    """512×512 점수. 박스(x0, y0, x1, y1) 안만 양수다."""
    s = np.full((len(TARGETS), 512, 512), -5.0, dtype=np.float32)
    for name, (x0, y0, x1, y1) in (("Left Lung", left_box), ("Right Lung", right_box)):
        s[TARGETS.index(name), y0:y1, x0:x1] = 5.0
    return s


@pytest.fixture
def db(monkeypatch, tmp_path):
    fake = FakeDb()
    fake.store["ai_results"] = {}
    monkeypatch.setattr(cases.firebase_app, "db", lambda: fake)
    monkeypatch.setattr(cases, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(segmentation, "data_dir", lambda: tmp_path)
    fake.store["cases"]["c1"] = {
        "status": "in_review", "registrar_uid": "reg1", "reviewer_uids": ["revA", "revB"], "target_image_id": "i1",
    }
    fake.store["images"]["i1"] = {"case_id": "c1", "storage_path": "originals/c1/i1.png"}
    (tmp_path / "originals/c1").mkdir(parents=True)
    (tmp_path / "originals/c1/i1.png").write_bytes(png(ORIGINAL))
    fake.tmp_path = tmp_path
    fake.calls = 0

    def predict(gray):
        fake.calls += 1
        # 영상 오른편(256~512)이 환자 왼쪽 폐, 왼편(0~256)이 오른쪽 폐
        return fake_scores((256, 0, 512, 512), (0, 0, 256, 512)), TARGETS

    monkeypatch.setattr(segmentation, "_predict", predict)
    return fake


# --- 계산 ---

def test_preprocess_resizes_and_scales_like_torchxrayvision():
    x = segmentation.preprocess(np.array([[0, 255], [255, 0]], dtype=np.uint8))
    assert x.shape == (512, 512) and x.dtype == np.float32
    assert x.min() == pytest.approx(-1024) and x.max() == pytest.approx(1024)


def test_lung_masks_threshold_and_resize_to_original():
    scores = fake_scores((256, 0, 512, 256), (0, 256, 256, 512))
    left, right = segmentation.lung_masks(scores, TARGETS, (100, 200))
    assert left.shape == right.shape == (100, 200) and left.dtype == bool
    assert left[:50, 100:].all() and not left[50:, :].any() and not left[:, :100].any()
    assert right[50:, :100].all() and not right[:50, :].any()


def test_stats_and_roi_in_lung():
    left = np.zeros((10, 10), bool)
    right = np.zeros((10, 10), bool)
    left[:, 5:] = True  # 50%
    right[:5, :5] = True  # 25%
    assert segmentation.stats(left, right) == {"lung_ratio": 0.75, "left_ratio": 0.5, "right_ratio": 0.25}
    mask = left | right
    assert segmentation.roi_in_lung(mask, {"x": 5, "y": 0, "w": 5, "h": 10}) == 1.0  # 전부 폐 안
    assert segmentation.roi_in_lung(mask, {"x": 0, "y": 5, "w": 5, "h": 5}) == 0.0  # 폐 밖
    assert segmentation.roi_in_lung(mask, {"x": 0, "y": 0, "w": 10, "h": 10}) == 0.75
    assert segmentation.roi_in_lung(mask, None) is None


def test_mask_file_round_trip_keeps_left_and_right():
    left = np.zeros((4, 6), bool)
    right = np.zeros((4, 6), bool)
    left[:, 3:] = True
    right[1:3, :2] = True
    got_left, got_right = segmentation.decode_mask(segmentation.encode_mask(left, right))
    assert (got_left == left).all() and (got_right == right).all()


def test_overlay_draws_contours_without_changing_original():
    gray = np.full((64, 64), 100, np.uint8)
    left = np.zeros((64, 64), bool)
    left[10:50, 30:60] = True
    rgb = segmentation.overlay(gray, left, np.zeros_like(left))
    assert rgb.shape == (64, 64, 3) and (rgb != 100).any()
    assert (gray == 100).all()


# --- 실행·저장 ---

def test_run_saves_mask_file_and_record_with_model_info(db):
    result, created = segmentation.run(REV_A, "c1")
    assert created and db.calls == 1
    rec = db.store["ai_results"]["i1_pspnet4"]
    assert rec["task"] == "lung_segmentation" and rec["model_version"] == "pspnet4"
    assert "torchxrayvision" in rec["model"] and "github.com/mlmed/torchxrayvision" in rec["model_source"]
    assert rec["executed_by"] == "revA" and rec["case_id"] == "c1" and rec["image_id"] == "i1"
    assert rec["stats"] == {"lung_ratio": 1.0, "left_ratio": 0.5, "right_ratio": 0.5}
    assert (db.tmp_path / rec["mask_path"]).exists()
    assert (db.tmp_path / "originals/c1/i1.png").read_bytes() == png(ORIGINAL)  # 원본은 그대로


def test_run_twice_does_not_infer_again(db):
    segmentation.run(REV_A, "c1")
    _, created = segmentation.run(MANAGER, "c1")
    assert not created and db.calls == 1
    assert len(db.store["ai_results"]) == 1


def test_saved_result_is_shown_again_with_masks(db):
    assert segmentation.get_result(MANAGER, "c1") is None
    segmentation.run(REV_A, "c1")
    saved = segmentation.get_result(MANAGER, "c1")
    assert saved["stats"]["lung_ratio"] == 1.0
    assert saved["left"].shape == ORIGINAL.shape and saved["left"][:, 200:].all()


def test_unassigned_reviewer_cannot_run_or_see(db):
    with pytest.raises(CaseError):
        segmentation.run(REV_OTHER, "c1")
    with pytest.raises(CaseError):
        segmentation.get_result(REV_OTHER, "c1")
    assert db.calls == 0


def test_missing_image_file_is_explained(db):
    (db.tmp_path / "originals/c1/i1.png").unlink()
    with pytest.raises(segmentation.SegmentationError, match="원본 영상 파일이 없어"):
        segmentation.run(REV_A, "c1")


def test_model_failure_is_explained_and_nothing_saved(db, monkeypatch):
    def boom(gray):
        raise MemoryError()

    monkeypatch.setattr(segmentation, "_predict", boom)
    with pytest.raises(segmentation.SegmentationError, match="MemoryError"):
        segmentation.run(REV_A, "c1")
    assert db.store["ai_results"] == {} and not (db.tmp_path / "results").exists()


def test_record_failure_removes_mask_file(db):
    db.fail_set = True
    with pytest.raises(segmentation.SegmentationError, match="기록을 저장하지 못했습니다"):
        segmentation.run(REV_A, "c1")
    assert not (db.tmp_path / "results/i1/ai_pspnet4.png").exists()
