"""CLAHE ROI 분석 (보고서 03장 3-1 'ROI 분석', 그림 3-2, 담당: 안진성).

prepare_samples.py가 만든 정상 원본과 그 가공본(어둡게·대비 낮게·잡음), AP 저대비 영상에
폐 안쪽 같은 자리의 ROI 하나를 정하고, CLAHE clip 1/2/4/8(tile 8) 전후의 ROI 평균·분산·표준편차를 비교한다.
어둡게 만든 영상은 tile 2/16도 비교한다. 통계는 앱과 같은 함수(clahe.apply, roi.roi_stats)로 계산한다.
결과는 results/experiment_clahe_roi/ 에 저장한다 (저장소에는 올리지 않는다).

    python scripts/experiment_clahe_roi.py [영상_폴더]   (기본값 data/samples)
"""
import csv
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pacs.algorithms import clahe  # noqa: E402
from pacs.roi import roi_stats  # noqa: E402

OUT = Path("results/experiment_clahe_roi")
ROI = {"x": 200, "y": 360, "w": 200, "h": 260}  # 1024×1024 영상의 영상 왼편(환자 오른쪽) 폐 안쪽
IMAGES = [("정상 원본 A", "00020287_000"), ("어둡게 (A 가공)", "00020287_000__dark"),
          ("정상 원본 B", "00019824_000"), ("대비 낮게 (B 가공)", "00019824_000__lowcontrast"),
          ("정상 원본 C", "00027057_000"), ("잡음 (C 가공)", "00027057_000__noise"),
          ("AP 저대비", "00007322_030")]
CLIPS = [None, 1.0, 2.0, 4.0, 8.0]  # None = 처리 전


def _save_figure(plt, font_manager, src, hists):
    """왼쪽 = ROI 위치, 가운데·오른쪽 = 어둡게·잡음 영상의 clip별 ROI 히스토그램."""
    for name in ("Malgun Gothic", "AppleGothic", "Noto Sans CJK KR", "NanumGothic"):
        if any(name in f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(1, 3, figsize=(16, 5), gridspec_kw={"width_ratios": [1, 1.4, 1.4]})
    x, y, w, h = ROI["x"], ROI["y"], ROI["w"], ROI["h"]
    ax[0].imshow(cv2.imread(str(src / "00020287_000.png"), 0), cmap="gray", vmin=0, vmax=255)
    ax[0].add_patch(plt.Rectangle((x, y), w, h, fill=False, ec="red", lw=2))
    ax[0].set_title(f"ROI x={x}, y={y}, {w}×{h}")
    ax[0].axis("off")

    def plot(a, items, title):
        for key, label, color in items:
            a.plot(hists[key], label=label, color=color, lw=1.3)
        a.set_title(title)
        a.set_xlabel("밝기")
        a.set_ylabel("픽셀 수")
        a.set_xlim(0, 255)
        a.legend()

    plot(ax[1], [(("00020287_000", None), "정상 원본 A", "black"), (("00020287_000__dark", None), "어둡게", "gray"),
                 (("00020287_000__dark", 2.0), "어둡게 + clip 2", "tab:blue"),
                 (("00020287_000__dark", 8.0), "어둡게 + clip 8", "tab:red")], "어둡게 만든 영상의 ROI 히스토그램")
    plot(ax[2], [(("00027057_000", None), "정상 원본 C", "black"), (("00027057_000__noise", None), "잡음", "gray"),
                 (("00027057_000__noise", 2.0), "잡음 + clip 2", "tab:blue"),
                 (("00027057_000__noise", 8.0), "잡음 + clip 8", "tab:red")], "잡음 영상의 ROI 히스토그램")
    ymax = max(ax[1].get_ylim()[1], ax[2].get_ylim()[1])
    ax[1].set_ylim(0, ymax)
    ax[2].set_ylim(0, ymax)
    fig.tight_layout()
    fig.savefig(OUT / "clahe_roi_hist.png", dpi=120, facecolor="white")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    src = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("data/samples")
    missing = [n for _, n in IMAGES if not (src / f"{n}.png").exists()]
    if missing:
        sys.exit(f"{src}에 영상이 없습니다: {', '.join(missing)}\nscripts/prepare_samples.py를 먼저 실행하세요.")
    OUT.mkdir(parents=True, exist_ok=True)

    rows, hists = [], {}
    for label, name in IMAGES:
        img = cv2.imread(str(src / f"{name}.png"), 0)
        for clip in CLIPS:
            res = img if clip is None else clahe.apply(img, clip_limit=clip, tile_grid_size=8)
            s = roi_stats(res, ROI)
            rows.append([label, name, "처리 전" if clip is None else clip, 8, s["mean"], s["variance"], s["std"]])
            hists[(name, clip)] = s["histogram"]
    dark = cv2.imread(str(src / "00020287_000__dark.png"), 0)
    for tile in (2, 16):
        s = roi_stats(clahe.apply(dark, clip_limit=2.0, tile_grid_size=tile), ROI)
        rows.append(["어둡게 (A 가공)", "00020287_000__dark", 2.0, tile, s["mean"], s["variance"], s["std"]])

    header = ["영상", "파일", "clip", "tile", "평균", "분산", "표준편차"]
    with open(OUT / "clahe_roi.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

    # matplotlib는 앱에 필요 없어 requirements.txt에 넣지 않았다. 없으면 표만 저장한다.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except ImportError:
        plt = None
        print("matplotlib가 없어 그림은 건너뜁니다 (python -m pip install matplotlib 후 다시 실행).")
    if plt is not None:
        _save_figure(plt, font_manager, src, hists)

    table = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    table += ["| " + " | ".join(str(v) for v in r) + " |" for r in rows]
    report = [
        "# CLAHE ROI 분석 (scripts/experiment_clahe_roi.py)", "",
        f"ROI: x={ROI['x']}, y={ROI['y']}, 가로 {ROI['w']}, 세로 {ROI['h']} (원본 픽셀 좌표)", "",
        *table, "",
        "그림: clahe_roi_hist.png" if plt is not None else "그림: matplotlib가 없어 만들지 않음",
    ]
    (OUT / "results.md").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))
    print(f"\n저장한 곳: {OUT.resolve()}")


if __name__ == "__main__":
    main()
