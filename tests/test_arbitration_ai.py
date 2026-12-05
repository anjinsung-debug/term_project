"""중재 화면의 AI 폐 분할 참고 정보 계산 (Issue #67). 화면은 배포 화면에서 사람이 확인한다."""
import numpy as np

from pacs import segmentation


def _lungs():
    # 10×20 영상: 왼쪽 폐 = x 0~4, 오른쪽 폐 = x 15~19 (y 전체)
    left = np.zeros((10, 20), bool)
    right = np.zeros((10, 20), bool)
    left[:, 0:5] = True
    right[:, 15:20] = True
    return left, right


def test_roi_in_lung_pair_both_rois():
    left, right = _lungs()
    a = {"x": 0, "y": 0, "w": 5, "h": 10}   # 전부 왼쪽 폐 안
    b = {"x": 3, "y": 0, "w": 4, "h": 10}   # 4칸 중 2칸이 폐 안
    out = segmentation.roi_in_lung_pair(left, right, a, b)
    assert out == {"a": 1.0, "b": 0.5, "diff": -0.5}


def test_roi_in_lung_pair_uses_both_lungs():
    left, right = _lungs()
    b = {"x": 15, "y": 2, "w": 5, "h": 5}   # 오른쪽 폐 안
    out = segmentation.roi_in_lung_pair(left, right, None, b)
    assert out == {"a": None, "b": 1.0, "diff": None}


def test_roi_in_lung_pair_outside_and_none():
    left, right = _lungs()
    a = {"x": 6, "y": 0, "w": 8, "h": 10}   # 폐 사이 (폐 밖)
    assert segmentation.roi_in_lung_pair(left, right, a, None) == {"a": 0.0, "b": None, "diff": None}
    assert segmentation.roi_in_lung_pair(left, right, None, None) == {"a": None, "b": None, "diff": None}


def test_matches_checks_image_and_size():
    left, right = _lungs()
    result = {"image_id": "img1", "left": left, "right": right}
    assert segmentation.matches(result, "img1", (10, 20))
    assert not segmentation.matches(result, "img2", (10, 20))      # 영상을 다시 올림
    assert not segmentation.matches(result, "img1", (20, 10))      # 크기가 다름
    assert not segmentation.matches(None, "img1", (10, 20))


def test_overlay_custom_colors_do_not_use_roi_blue():
    left, right = _lungs()
    gray = np.full((10, 20), 50, np.uint8)
    rgb = segmentation.overlay(gray, left, right, segmentation.ARBITRATION_LUNG_COLORS)
    colors = {tuple(c) for c in rgb.reshape(-1, 3)}
    assert (255, 215, 0) in colors           # 노란 윤곽선
    assert (77, 163, 255) not in colors      # B ROI 파랑(#4da3ff)과 겹치지 않음
    assert rgb.shape == (10, 20, 3)


def test_overlay_default_colors_unchanged():
    left, right = _lungs()
    gray = np.full((10, 20), 50, np.uint8)
    colors = {tuple(c) for c in segmentation.overlay(gray, left, right).reshape(-1, 3)}
    assert (255, 140, 0) in colors and (77, 163, 255) in colors   # 케이스 상세 화면은 그대로
