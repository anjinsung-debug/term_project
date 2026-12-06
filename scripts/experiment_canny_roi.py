"""Canny ROI 분석 (보고서 03장 '알고리즘별 필수 검증 - ROI 분석', 담당: 고영민).

같은 흉부 X-ray를 원본·어둡게·대비 낮게·잡음·흐림으로 가공하고(experiment_review.py와 같은 가공, 같은 seed),
폐 안쪽 ROI 하나를 정해 ROI 좌표·크기를 기록한 뒤
- ROI 밝기 평균·분산·표준편차 (Canny 입력 영상 기준)
- 임계값 3쌍에서 ROI 안 Canny 경계 비율 (영상 전체에 Canny → ROI 잘라 셈. reference_info와 같은 방식)
- ROI 밝기 히스토그램 그림
을 results/experiment_canny_roi/ 에 저장한다 (저장소에는 올리지 않는다).

    python scripts/experiment_canny_roi.py 흉부X-ray.png
"""
import csv
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pacs.algorithms import canny  # noqa: E402
from prepare_samples import degrade  # noqa: E402
from experiment_review import SEED, THRESHOLD_PAIRS, VARIANTS, VARIANT_LABELS, read_gray  # noqa: E402

OUT = Path("results/experiment_canny_roi")
# 폐 안쪽 ROI (영상 오른편 = 환자 왼쪽 폐 가운데). 영상 크기에 대한 비율로 정해 다른 크기 영상에도 쓴다.
ROI_FRAC = {"x": 0.62, "y": 0.30, "w": 0.17, "h": 0.22}


def roi_box(shape):
    h, w = shape
    return {"x": int(ROI_FRAC["x"] * w), "y": int(ROI_FRAC["y"] * h),
            "w": int(ROI_FRAC["w"] * w), "h": int(ROI_FRAC["h"] * h)}


def crop(img, r):
    return img[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def _save_figure(plt, font_manager, base, r, hists):
    """왼쪽 = ROI 위치, 오른쪽 = 가공별 ROI 밝기 히스토그램."""
    for name in ("Malgun Gothic", "AppleGothic", "Noto Sans CJK KR", "NanumGothic"):
        if any(name in f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5), gridspec_kw={"width_ratios": [1, 1.6]})
    ax1.imshow(base, cmap="gray", vmin=0, vmax=255)
    ax1.add_patch(plt.Rectangle((r["x"], r["y"]), r["w"], r["h"], fill=False, ec="#f47230", lw=2))
    ax1.set_title(f"ROI x={r['x']}, y={r['y']}, {r['w']}×{r['h']}", fontsize=11)
    ax1.axis("off")
    colors = {"원본": "#1f1f1f", "어둡게": "#257de0", "대비 낮게": "#00b894", "잡음": "#f47230", "흐림": "#ee7fac"}
    for name, hist in hists.items():
        ax2.plot(hist, color=colors[name], lw=1.6, label=name)
    ax2.set_xlabel("밝기 (0~255)")
    ax2.set_ylabel("ROI 픽셀 수")
    ax2.set_title("가공별 ROI 밝기 히스토그램 (Canny 입력)", fontsize=11, loc="left")
    ax2.legend(frameon=False)
    for s in ("top", "right"):
        ax2.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "canny_roi_hist.png", dpi=150, facecolor="white")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = Path(sys.argv[1])
    base = read_gray(path)
    r = roi_box(base.shape)
    rng = np.random.default_rng(SEED)  # experiment_review.py의 Canny 실험과 같은 가공 결과
    OUT.mkdir(parents=True, exist_ok=True)

    rows, hists = [], {}
    for variant in VARIANTS:
        img = base if variant == "original" else degrade(base, variant, rng)
        part = crop(img, r).astype(np.float64)
        row = {"가공": VARIANT_LABELS[variant], "ROI 평균": round(part.mean(), 2),
               "ROI 분산": round(part.var(), 2), "ROI 표준편차": round(part.std(), 2)}
        for low, high in THRESHOLD_PAIRS:
            edges = canny.apply(img, low_threshold=low, high_threshold=high)
            row[f"ROI 경계 {low}/{high} (%)"] = round(canny.edge_ratio(crop(edges, r)) * 100, 3)
        rows.append(row)
        hists[VARIANT_LABELS[variant]] = np.bincount(crop(img, r).ravel(), minlength=256)

    with open(OUT / "canny_roi.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    # ROI 위치 그림 + 히스토그램. matplotlib는 앱에 필요 없어 requirements.txt에 넣지 않았다. 없으면 표만 저장한다.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except ImportError:
        plt = None
        print("matplotlib가 없어 그림은 건너뜁니다 (python -m pip install matplotlib 후 다시 실행).")
    if plt is not None:
        _save_figure(plt, font_manager, base, r, hists)

    keys = list(rows[0])
    table = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    table += ["| " + " | ".join(str(x[k]) for k in keys) + " |" for x in rows]
    report = [
        "# Canny ROI 분석 (scripts/experiment_canny_roi.py, seed 2026)", "",
        f"입력 영상: {path.name} ({base.shape[1]}x{base.shape[0]})",
        f"ROI: x={r['x']}, y={r['y']}, 가로 {r['w']}, 세로 {r['h']} (영상 오른편 폐 안쪽, 원본 픽셀 좌표)", "",
        *table, "",
        "그림: canny_roi_hist.png (왼쪽 = ROI 위치, 오른쪽 = 가공별 ROI 밝기 히스토그램)" if plt is not None
        else "그림: matplotlib가 없어 만들지 않음",
    ]
    (OUT / "results.md").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))
    print(f"\n저장한 곳: {OUT.resolve()}")


if __name__ == "__main__":
    main()
