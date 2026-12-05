import streamlit as st
import streamlit.components.v1 as components
import google.generativeai as genai
from PIL import Image
from datetime import datetime
import time

# -----------------------------------------------------------------------------
# 0. 세션 상태 초기화
# -----------------------------------------------------------------------------
if "seller_input" not in st.session_state:
    st.session_state.seller_input = ""

if "uploader_key" not in st.session_state:
    st.session_state.uploader_key = 0

if "purpose_input" not in st.session_state:
    st.session_state.purpose_input = "제미나이 웹 앱 개발, 파이썬 자동화, 다중 엑셀/PDF 창 멀티태스킹 (고사양 3D 게임은 안 함)"

if "appraisal_history" not in st.session_state:
    st.session_state.appraisal_history = []

if "comparison_table" not in st.session_state:
    st.session_state.comparison_table = ""

def reset_all_inputs():
    st.session_state.seller_input = ""
    st.session_state.uploader_key += 1

def optimize_image(uploaded_file, max_size=1024):
    """글자 인식률은 유지하면서 API 전송 속도를 높이기 위해 이미지를 리사이징·경량화합니다."""
    img = Image.open(uploaded_file)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    return img

# -----------------------------------------------------------------------------
# 1. 페이지 설정 및 커스텀 CSS
# -----------------------------------------------------------------------------
st.set_page_config(page_title="AI 중고 시세 판독기", page_icon="🔍", layout="wide")

st.markdown("""
    <style>
    html, body, .stApp {
        background-color: #F4F6F9;
        color: #111827;
        overflow-x: hidden !important;
        max-width: 100% !important;
        overscroll-behavior-x: none;
    }
    h1, h2, h3 {
        color: #1E3A8A;
        font-weight: 700;
    }
    .stTextInput input, .stTextArea textarea {
        background-color: #FFFFFF !important;
        color: #111827 !important;
        font-size: 16px !important;
    }
    </style>
""", unsafe_allow_html=True)

components.html("""
    <script>
    const doc = window.parent.document;
    const disableSelectKeyboard = () => {
        doc.querySelectorAll('div[data-baseweb="select"] input').forEach(el => {
            el.setAttribute('readonly', 'readonly');
            el.setAttribute('inputmode', 'none');
        });
    };
    disableSelectKeyboard();
    new MutationObserver(disableSelectKeyboard).observe(doc.body, { childList: true, subtree: true });
    </script>
""", height=0, width=0)

# -----------------------------------------------------------------------------
# 2. API 설정
# -----------------------------------------------------------------------------
st.title("🔍 AI 종합 중고매물 감정평가사")
st.markdown("**사진 여러 장 업로드 또는 본문 텍스트 복사붙여넣기 중 편한 방법을 사용하세요. (고속 스트리밍 판독 적용)**")

gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
if not gemini_api_key:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

genai.configure(api_key=gemini_api_key)

# -----------------------------------------------------------------------------
# 3. 레이아웃 분할
# -----------------------------------------------------------------------------
col1, col2 = st.columns([1, 1.25], gap="large")

with col1:
    st.markdown("### 📥 매물 정보 입력")
    
    category = st.selectbox(
        "카테고리 선택",
        ["PC / 조립컴퓨터 / 노트북", "스마트폰 / 태블릿", "일반 가전", "가구 / 인테리어", "기타"]
    )
    
    st.text_input(
        "🎯 구매 목적 (판독 기준)",
        key="purpose_input",
        help="해당 용도에 스펙과 성능이 충분한지도 함께 판독합니다."
    )
    
    uploaded_files = st.file_uploader(
        "📸 매물 스크린샷 (여러 장 동시 업로드 가능)",
        type=["jpg", "jpeg", "png"],
        accept_multiple_files=True,
        key=f"uploader_{st.session_state.uploader_key}"
    )
    
    if uploaded_files:
        st.caption(f"✅ 총 {len(uploaded_files)}장의 이미지가 선택되었습니다. (전송 시 자동 고속 최적화)")
        preview_cols = st.columns(min(len(uploaded_files), 4))
        for idx, file in enumerate(uploaded_files):
            with preview_cols[idx % 4]:
                st.image(file, use_container_width=True)
    
    st.text_area(
        "📝 판매글 텍스트 (선택 - 글만 복사해 넣어도 됨)",
        height=170,
        key="seller_input",
        placeholder="예: 5600x 3070 32gb 본체 82만원에 팝니다."
    )
    
    btn_col1, btn_col2 = st.columns([2.5, 1.2])
    with btn_col1:
        analyze_btn = st.button("🚀 AI 시세 판독 시작", type="primary", use_container_width=True)
    with btn_col2:
        st.button("🗑️ 전체 리셋", on_click=reset_all_inputs, use_container_width=True)

with col2:
    tab_result, tab_history = st.tabs([
        "📊 AI 판독 결과 보고서",
        f"🗂️ 판독 기록 보관함 ({len(st.session_state.appraisal_history)})"
    ])
    
    with tab_result:
        if analyze_btn:
            if not uploaded_files and not st.session_state.seller_input.strip():
                st.warning("⚠️ 사진을 업로드하거나 텍스트를 입력해 주세요. (둘 중 하나는 필수입니다)")
            else:
                try:
                    model = genai.GenerativeModel('gemini-3.8-flash')
                    purpose_text = st.session_state.purpose_input.strip() or "일반적인 실사용 및 가성비 기준"
                    
                    base_prompt = f"""
                    너는 냉정하고 빠른 중고 물품 감정평가사야. 제공된 모든 이미지와 텍스트를 종합 분석해 군더더기 없이 핵심만 간결하게 보고서를 작성해줘.
                    구매 목적: [{purpose_text}]
                    
                    [분석 규칙]
                    1. 이미지 속 스펙 표·글자와 본문 텍스트에서 '판매자 제시가', '모델명', '상세 스펙', '외관 상태'를 정확히 추출할 것.
                    2. 출시 당시 신품가 및 중고 감가상각을 반영한 'AI 산정 적정 중고가'를 도출할 것.
                    3. 구매 목적 [{purpose_text}] 적합성을 명확히 판정하고, 네고 멘트와 현장 점검 체크리스트를 작성할 것.
                    """
                    
                    if category == "PC / 조립컴퓨터 / 노트북":
                        base_prompt += """
                        [PC 특수 규칙]
                        - 최근 RAM 시세 폭등(DDR4 16GB 신품 1장 약 6.5만 원)을 반영할 것.
                        - 개발/다중 작업용 32GB 램 충족 여부, CPU·SSD·파워 구성을 냉정히 평가할 것.
                        """
                        
                    format_prompt = """
                    [출력 양식 (핵심 위주 간결하게)]
                    ### 🏷️ 제품 식별 및 스펙 요약
                    - (모델명 / 핵심 스펙 / 상태 특이사항 / 추정 신품가)
                    
                    ### 💰 시세 평가
                    - **판매자 제시가:** OOO 원
                    - **AI 산정 적정 중고가:** OOO 원 ~ OOO 원
                    - **가격 차이:** (적정가 대비 비쌈/적정/꿀매물 명시)
                    
                    ### 💡 구매 목적 적합성 및 최종 판독
                    (바가지 여부 및 지정된 목적 적합성 2~3줄 핵심 결론)
                    
                    ### 💬 당근 채팅 네고 멘트
                    > (바로 복사해 보낼 수 있는 정중한 가격 조율 문구 2줄 이내)
                    
                    ### ✅ 직거래 필수 체크리스트
                    - (핵심 점검 항목 3가지)
                    """
                    
                    final_prompt = base_prompt + format_prompt
                    if st.session_state.seller_input:
                        final_prompt += f"\n\n[판매글 텍스트]\n{st.session_state.seller_input}"
                    
                    content_to_send = [final_prompt]
                    if uploaded_files:
                        for file in uploaded_files:
                            content_to_send.append(optimize_image(file))
                    
                    # 스트리밍 출력 함수 (첫 글자부터 즉시 화면 표시 + 실패 시 1회 자동 재시도)
                    def stream_response():
                        for attempt in range(2):
                            try:
                                response = model.generate_content(content_to_send, stream=True)
                                has_yielded = False
                                for chunk in response:
                                    if chunk.text:
                                        has_yielded = True
                                        yield chunk.text
                                if has_yielded:
                                    return
                            except Exception as err:
                                if attempt == 0:
                                    time.sleep(1)
                                    continue
                                raise err

                    with st.container(border=True):
                        report_text = st.write_stream(stream_response())
                    
                    if report_text:
                        if st.session_state.seller_input.strip():
                            first_line = st.session_state.seller_input.strip().splitlines()[0][:35]
                        elif uploaded_files:
                            first_line = f"{uploaded_files[0].name} 외 {len(uploaded_files)-1}장" if len(uploaded_files) > 1 else uploaded_files[0].name
                        else:
                            first_line = "매물"

                        st.session_state.appraisal_history.insert(0, {
                            "time": datetime.now().strftime("%H:%M:%S"),
                            "category": category,
                            "title": first_line,
                            "report": report_text
                        })
                        st.session_state.comparison_table = ""
                        
                except Exception as e:
                    st.error(f"판독 중 오류가 발생했습니다 (사진 장수를 2~3장 이내로 줄이거나 텍스트를 함께 넣어보세요): {str(e)}")
        else:
            st.info("좌측에 스크린샷을 올리거나 텍스트를 붙여넣은 뒤 판독 시작 버튼을 눌러주세요.")

    with tab_history:
        if not st.session_state.appraisal_history:
            st.info("아직 판독한 매물 기록이 없습니다. 매물을 감정하면 이곳에 자동으로 쌓여 서로 비교할 수 있습니다.")
        else:
            top_col1, top_col2 = st.columns([2.5, 1.2])
            with top_col1:
                compare_btn = st.button(
                    "📊 저장된 매물 한눈에 비교표 만들기",
                    type="primary",
                    use_container_width=True,
                    disabled=(len(st.session_state.appraisal_history) < 2)
                )
            with top_col2:
                if st.button("🧹 전체 기록 삭제", use_container_width=True):
                    st.session_state.appraisal_history = []
                    st.session_state.comparison_table = ""
                    st.rerun()

            if len(st.session_state.appraisal_history) < 2:
                st.caption("💡 매물을 2개 이상 판독하면 AI 종합 비교표 버튼이 활성화됩니다.")

            if compare_btn and len(st.session_state.appraisal_history) >= 2:
                with st.spinner("저장된 모든 매물의 스펙과 가성비를 비교 분석 중입니다..."):
                    try:
                        model = genai.GenerativeModel('gemini-3.8-flash')
                        history_text = ""
                        for i, item in enumerate(st.session_state.appraisal_history, 1):
                            history_text += f"\n--- [후보 {i}: {item['title']} ({item['time']})] ---\n{item['report']}\n"
                        
                        compare_prompt = f"""
                        다음은 사용자가 판독한 여러 중고 매물의 감정 보고서 목록이야.
                        사용자의 구매 목적: [{st.session_state.purpose_input}]
                        
                        [작성 양식]
                        ### 🏆 매물 종합 비교표
                        | 순위 | 매물명/핵심스펙 | 판매자 제시가 | AI 적정 중고가 | 목적 적합성 | 한줄 평가 |
                        |---|---|---|---|---|---|
                        (가성비와 목적 적합성 순으로 정렬)
                        
                        ### 🎯 최종 구매 추천 1순위 및 이유
                        (어떤 매물을 얼마에 네고해서 사는 것이 가장 유리한지 3줄 이내 요약)
                        
                        [판독 보고서 목록]
                        {history_text}
                        """
                        comp_res = model.generate_content(compare_prompt)
                        st.session_state.comparison_table = comp_res.text
                    except Exception as e:
                        st.error(f"비교표 생성 중 오류가 발생했습니다: {str(e)}")

            if st.session_state.comparison_table:
                with st.container(border=True):
                    st.markdown(st.session_state.comparison_table)
            
            st.markdown("#### 📋 개별 판독 상세 내역")
            for idx, item in enumerate(st.session_state.appraisal_history):
                label = f"[{item['time']}] {item['category']} — {item['title']}"
                with st.expander(label, expanded=(idx == 0 and not st.session_state.comparison_table)):
                    st.markdown(item["report"])
