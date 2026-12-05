"""중재 화면 (관리 담당). 불일치로 판정된 케이스의 두 검토 결과를 비교하고 최종 결과를 확정한다.

- 판정에는 겹침 비율만 썼다. 여기서 보여주는 ROI 통계 차이와 Canny 경계 비율은 판단을 돕는 참고 정보다 (CLAUDE.md).
- AI 폐 분할(pacs/segmentation.py) 결과가 있으면 폐 윤곽선을 겹쳐 보고, ROI가 폐 안에 든 비율을 참고 표에 넣는다.
  이것도 참고 정보다. 추론은 서버 메모리(2GB) 때문에 화면을 열 때 자동으로 돌리지 않고 버튼으로만 한다 (Issue #67).
- 확정은 reviews.arbitrate가 중재 의견 저장과 상태 변경(중재 중 → 완료)을 한 트랜잭션으로 한다.
"""
import streamlit as st

from pacs import auth, cases, comparison as comparison_mod, config, processing, reviews, segmentation, viewer, workflow

user = auth.require_login()
st.header("중재")
if user["role"] != "manager":
    st.info("관리 담당자만 쓰는 화면입니다.")
    st.stop()

ERRORS = (reviews.ReviewError, workflow.TransitionError, cases.CaseError, PermissionError)

# 확정하면 케이스가 목록에서 빠져 화면이 바로 바뀐다. 알림(toast)은 금방 사라지므로 결과를 한 번 더 남겨 보여준다.
done = st.session_state.pop("arbitration_done", None)
if done:
    st.success(done)

rows = cases.list_cases(user, status="arbitration")
if not rows:
    st.info("중재할 케이스가 없습니다. 두 검토자의 ROI가 어긋난 케이스가 여기에 나타납니다.")
    st.stop()

by_id = {r["id"]: r for r in rows}
case_id = st.selectbox(
    "중재할 케이스",
    list(by_id),
    format_func=lambda i: f"{by_id[i]['mock_id']} · {config.LABELS[by_id[i]['urgency']]}",
)

try:
    case = cases.get_case(user, case_id)
    comp = reviews.get_comparison(user, case_id)
    both = reviews.list_reviews(user, case_id)
    image = cases.load_image(user, comp["image_id"] if comp else case["target_image_id"])
except ERRORS as e:
    st.error(str(e))
    st.stop()
if not comp:
    st.warning("판정 기록이 없습니다. 두 검토가 모두 제출됐는지 확인해 주세요.")
    st.stop()

a_uid, b_uid = comp["reviewer_uids"]
names = workflow.display_names(user, [a_uid, b_uid])
roi_a, roi_b = comp.get("roi_a"), comp.get("roi_b")


def roi_text(r):
    return f"x={r['x']}, y={r['y']}, 가로 {r['w']}, 세로 {r['h']}" if r else "ROI 없음"


iou = comp.get("iou")
c1, c2, c3 = st.columns(3)
c1.metric("판정", config.LABELS[comp["verdict"]])
c2.metric("겹침 비율(IoU)", f"{iou:.2f}" if iou is not None else "계산 안 함")
c3.metric("일치 기준", f"{comp['iou_threshold']} 이상")
st.caption("교육용 결과입니다. 진단에 사용할 수 없습니다.")

if image["bytes"] is None:
    st.warning("이 컴퓨터에 영상 파일이 없습니다 (README '영상 파일 저장').")
    st.stop()
try:
    gray = viewer.to_gray(image["bytes"])
except ValueError as e:
    st.error(str(e))
    st.stop()

# --- AI 폐 분할 (참고 정보). 저장된 결과만 불러온다. 없으면 버튼으로 한 번 실행한다. ---
try:
    ai = segmentation.get_result(user, case_id)
except cases.CaseError as e:
    st.error(str(e))
    ai = None
ai_ok = segmentation.matches(ai, image["id"], gray.shape)
if ai is not None and not ai_ok:
    st.caption("저장된 AI 폐 분할 결과가 지금 영상과 달라(영상을 다시 올렸을 수 있음) 겹쳐 보지 않습니다.")
show_lungs = ai_ok and st.toggle("AI 폐 윤곽선 겹쳐 보기 (노란색)", value=True, key=f"arb_lungs_{case_id}")
base = segmentation.overlay(gray, ai["left"], ai["right"], segmentation.ARBITRATION_LUNG_COLORS) if show_lungs else gray

# 두 ROI를 색을 달리해 겹쳐 그린다. 새 ROI가 필요하면 이 영상 위에 그린다.
drawn = viewer.show(
    base, key=f"arb_{case_id}", select_roi=True,
    rois=[r for r in [(roi_a, f"A · {names.get(a_uid, a_uid)}", "red"), (roi_b, f"B · {names.get(b_uid, b_uid)}", "#4da3ff")] if r[0]],
)

# --- 두 검토자의 결과 ---
try:
    logs = {log["id"]: log for log in processing.list_logs(user, case_id)}  # 관리 담당은 모든 처리 이력을 본다
except ERRORS:
    logs = {}
left, right = st.columns(2)
for col, uid, label, r in ((left, a_uid, "A (빨간색)", roi_a), (right, b_uid, "B (파란색)", roi_b)):
    review = both.get(uid) or {}
    with col:
        st.markdown(f"**검토자 {label} · {names.get(uid, uid)}**")
        st.caption(f"ROI: {roi_text(r)}")
        st.caption(f"메모: {review.get('memo') or '없음'}")
        used = [logs[i] for i in review.get("processing_log_ids", []) if i in logs]
        st.caption(
            "사용한 처리: "
            + (", ".join(f"{config.LABELS.get(l['algorithm'], l['algorithm'])} {l['params']}" for l in used) or "없음")
        )

# --- 참고 정보: 판정에는 쓰지 않는다 ---
with st.expander("참고 정보: ROI 밝기 통계와 경계 비율 (판정에는 쓰지 않음)", expanded=True):
    try:
        info = comparison_mod.reference_info(gray, roi_a, roi_b)
    except ValueError as e:
        st.error(str(e))
    else:
        def fmt(key, value):
            # 경계 비율은 아주 작은 값이라(흉부 X-ray는 0.1% 안팎) %로 소수 셋째 자리까지 보여준다
            return f"{value * 100:.3f}%" if key == "edge_ratio" else f"{value:.2f}"

        def cell(side, key):
            return fmt(key, info[side][key]) if info[side] else "-"

        keys = ("mean", "std", "edge_ratio")
        table = {
            "항목": ["평균 밝기", "표준편차", "Canny 경계 비율"],
            "A": [cell("a", k) for k in keys],
            "B": [cell("b", k) for k in keys],
            "차이 (B - A)": [fmt(k, info["diff"][k]) for k in keys] if info["diff"] else ["-"] * 3,
        }
        if ai_ok:
            lung = segmentation.roi_in_lung_pair(ai["left"], ai["right"], roi_a, roi_b)

            def pct(v):
                return "-" if v is None else f"{v:.0%}"

            table["항목"].append("ROI가 폐 안에 든 비율 (AI)")
            table["A"].append(pct(lung["a"]))
            table["B"].append(pct(lung["b"]))
            table["차이 (B - A)"].append("-" if lung["diff"] is None else f"{lung['diff'] * 100:+.0f}%p")
        st.dataframe(table, hide_index=True)
        if info["a"] and info["b"]:
            st.bar_chart(
                {"A": info["a"]["histogram"], "B": info["b"]["histogram"]},
                x_label="밝기", y_label="ROI 픽셀 수", stack=False,
            )
        st.caption("경계 비율은 Canny 기본 설정으로 영상 전체의 경계를 뽑은 뒤 ROI 안에서 센 값입니다.")
    if ai_ok:
        st.caption(
            f"폐 안 비율은 AI 모델 {segmentation.MODEL} ({segmentation.MODEL_VERSION})이 찾은 폐 영역 기준입니다. "
            f"출처: {segmentation.MODEL_SOURCE}. 해부 구조만 구분하며 진단하지 않습니다."
        )
    elif ai is None:
        st.info("이 영상의 AI 폐 분할 결과가 아직 없습니다. 실행하면 폐 윤곽선과 'ROI가 폐 안에 든 비율'을 함께 볼 수 있습니다.")
        if st.button("AI 폐 분할 실행", key=f"arb_ai_run_{case_id}"):
            with st.spinner("AI 모델로 폐 영역을 찾는 중입니다. 서버에서 처음 실행할 때는 30초쯤 걸립니다."):
                try:
                    segmentation.run(user, case_id)
                except (segmentation.SegmentationError, cases.CaseError, PermissionError) as e:
                    st.error(str(e))
                else:
                    st.rerun()

# --- 확정 ---
with st.form(f"arbitrate_{case_id}"):
    st.markdown("**최종 결과 확정**")
    options = ["a", "b"] + (["custom"] if drawn else []) + ["none"]
    labels = {
        "a": f"검토자 A의 ROI ({roi_text(roi_a)})",
        "b": f"검토자 B의 ROI ({roi_text(roi_b)})",
        "custom": f"방금 그린 ROI ({roi_text(drawn)})",
        "none": "ROI 없음 (이상 소견 없음)",
    }
    choice = st.radio("최종 ROI", options, format_func=labels.get)
    if not drawn:
        st.caption("새 ROI로 확정하려면 위 영상에 네모를 그리면 선택지가 생깁니다.")
    reason = st.text_area(
        "중재 사유", max_chars=reviews.MEMO_MAX_LENGTH,
        placeholder="두 검토자에게 피드백으로 보여줍니다. 예: B가 병변 경계를 더 정확히 잡음",
    )
    if st.form_submit_button("확정하고 완료로 바꾸기", type="primary"):
        try:
            reviews.arbitrate(user, case_id, choice, reason, custom_roi=drawn if choice == "custom" else None)
        except ERRORS as e:
            st.error(str(e))
        else:
            labels_done = {"a": "검토자 A의 ROI", "b": "검토자 B의 ROI", "custom": "새로 그린 ROI", "none": "ROI 없음"}
            st.session_state["arbitration_done"] = (
                f"{by_id[case_id]['mock_id']} 중재를 확정했습니다 ({labels_done.get(choice, choice)}). 케이스가 완료로 바뀌었습니다."
            )
            st.rerun()
