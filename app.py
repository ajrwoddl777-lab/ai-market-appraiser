import streamlit as st
import google.generativeai as genai
from PIL import Image
from datetime import datetime

# -----------------------------------------------------------------------------
# 0. 세션 상태 초기화 (텍스트 리셋, 구매 목적, 판독 기록 보관함)
# -----------------------------------------------------------------------------
if "seller_input" not in st.session_state:
    st.session_state.seller_input = ""

if "purpose_input" not in st.session_state:
    st.session_state.purpose_input = "제미나이 웹 앱 개발, 파이썬 자동화, 다중 엑셀/PDF 창 멀티태스킹 (고사양 3D 게임은 안 함)"

if "appraisal_history" not in st.session_state:
    st.session_state.appraisal_history = []

def reset_text():
    st.session_state.seller_input = ""

# -----------------------------------------------------------------------------
# 1. 페이지 설정 및 커스텀 CSS
# -----------------------------------------------------------------------------
st.set_page_config(page_title="AI 중고 시세 판독기", page_icon="🔍", layout="wide")

st.markdown("""
    <style>
    .stApp { background-color: #F4F6F9; color: #111827; }
    h1, h2, h3 { color: #1E3A8A; font-weight: 700; }
    </style>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# 2. API 설정
# -----------------------------------------------------------------------------
st.title("🔍 AI 종합 중고매물 감정평가사")
st.markdown("**사진 여러 장 업로드 또는 본문 텍스트 복사붙여넣기 중 편한 방법을 사용하세요.**")

gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
if not gemini_api_key:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

genai.configure(api_key=gemini_api_key)

# -----------------------------------------------------------------------------
# 3. 레이아웃 분할 (좌측: 입력부 / 우측: 판독 결과 & 기록 비교)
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
    
    # 여러 장의 스크린샷을 동시에 올릴 수 있도록 accept_multiple_files=True 적용
    uploaded_files = st.file_uploader(
        "📸 매물 스크린샷 (여러 장 동시 업로드 가능)",
        type=["jpg", "jpeg", "png"],
        accept_multiple_files=True
    )
    
    if uploaded_files:
        st.caption(f"✅ 총 {len(uploaded_files)}장의 이미지가 선택되었습니다.")
        preview_cols = st.columns(min(len(uploaded_files), 4))
        for idx, file in enumerate(uploaded_files):
            with preview_cols[idx % 4]:
                st.image(file, use_container_width=True)
    
    st.text_area(
        "📝 판매글 텍스트 (선택 - 글만 복사해 넣어도 됨)",
        height=180,
        key="seller_input",
        placeholder="예: 5600x 3070 32gb 본체 82만원에 팝니다."
    )
    
    btn_col1, btn_col2 = st.columns([3, 1])
    with btn_col1:
        analyze_btn = st.button("🚀 AI 시세 판독 시작", type="primary", use_container_width=True)
    with btn_col2:
        st.button("🗑️ 리셋", on_click=reset_text, use_container_width=True)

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
                with st.spinner("AI가 매물 가격과 스펙을 종합 추출하여 시세를 분석 중입니다..."):
                    try:
                        model = genai.GenerativeModel('gemini-3.8-flash')
                        
                        purpose_text = st.session_state.purpose_input.strip() or "일반적인 실사용 및 가성비 기준"
                        
                        base_prompt = f"""
                        너는 세상에서 가장 냉정하고 정확한 중고 물품 감정평가사야. 
                        사용자가 제공한 여러 장의 이미지와 텍스트를 종합적으로 분석하여 아래 양식에 맞춰 감정 보고서를 작성해줘.
                        사용자의 구매 목적은 다음과 같아: [{purpose_text}]
                        
                        [분석 규칙]
                        1. 업로드된 모든 이미지 속 글자, 스펙 표, 제품 외관 상태와 본문 텍스트를 종합해 '판매자가 제시한 가격'을 스스로 찾아낼 것.
                        2. 제품의 정확한 모델명과 상세 스펙을 추출하고, 출시 당시 신품가(또는 현재 최저가)를 추정할 것.
                        3. 연식, 외관 상태, 사용감, 중고 감가상각률을 적용하여 'AI 산정 적정 중고가'를 냉정하게 도출할 것.
                        4. 사용자의 구매 목적 [{purpose_text}]에 이 매물이 적합한지 명확히 평가할 것.
                        5. 판매가가 적정가보다 높거나 협상이 필요한 경우, 상대방을 불쾌하게 하지 않으면서 합리적인 가격 조율을 제안하는 '당근 채팅 네고 멘트'를 함께 작성할 것.
                        """
                        
                        if category == "PC / 조립컴퓨터 / 노트북":
                            base_prompt += """
                            [PC 카테고리 특수 규칙]
                            - 현재 메모리(RAM) 가격이 폭등하여 DDR4 16GB 신품 1장이 약 65,000원임을 중고가 산정에 반드시 반영할 것.
                            - 메모리(RAM) 용량(멀티태스킹/개발 환경에서는 32GB 권장 여부), CPU 코어/세대, SSD 품질 및 디램 유무, 파워 안정성 관점에서 꼼꼼히 평가할 것.
                            """
                            
                        format_prompt = """
                        [출력 양식 (마크다운 포맷)]
                        ### 🏷️ 제품 식별 및 스펙 요약
                        (추출한 모델명, 스펙, 외관/상태 특이사항, 추정 신품가)
                        
                        ### 💰 시세 평가
                        - **판매자 제시가:** OOO 원 (AI가 자동 추출한 가격)
                        - **AI 산정 적정 중고가:** OOO 원 ~ OOO 원
                        - **가격 차이:** (적정가 대비 비싼지 싼지 명시)
                        
                        ### 💡 구매 목적 적합성 및 최종 판독 요약
                        (바가지 매물인지, 꿀매물인지, 지정된 구매 목적에 적합한지 3~4줄로 명확히 결론)
                        
                        ### 💬 당근 채팅 네고 멘트 추천
                        > (판매자에게 바로 복사해서 보낼 수 있는 정중하고 현실적인 가격 조율 문구)
                        """
                        
                        final_prompt = base_prompt + format_prompt
                        if st.session_state.seller_input:
                            final_prompt += f"\n\n[사용자가 복사해 넣은 텍스트]\n{st.session_state.seller_input}"
                        
                        # 다중 이미지를 모두 리스트에 담아 전달
                        content_to_send = [final_prompt]
                        if uploaded_files:
                            for file in uploaded_files:
                                image = Image.open(file)
                                content_to_send.append(image)
                            
                        response = model.generate_content(content_to_send)
                        report_text = response.text
                        
                        with st.container(border=True):
                            st.markdown(report_text)
                        
                        # 판독 기록 보관함에 자동 저장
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
                        
                    except Exception as e:
                        st.error(f"오류가 발생했습니다: {str(e)}")
        else:
            st.info("좌측에 스크린샷을 올리거나 텍스트를 붙여넣은 뒤 판독 시작 버튼을 눌러주세요.")

    with tab_history:
        if not st.session_state.appraisal_history:
            st.info("아직 판독한 매물 기록이 없습니다. 매물을 감정하면 이곳에 자동으로 쌓여 서로 비교할 수 있습니다.")
        else:
            top_col1, top_col2 = st.columns([3, 1])
            with top_col1:
                st.caption("최근 판독한 순서대로 정렬되어 있습니다. 여러 매물을 펼쳐 놓고 비교해 보세요.")
            with top_col2:
                if st.button("🧹 전체 기록 삭제", use_container_width=True):
                    st.session_state.appraisal_history = []
                    st.rerun()
            
            for idx, item in enumerate(st.session_state.appraisal_history):
                label = f"[{item['time']}] {item['category']} — {item['title']}"
                with st.expander(label, expanded=(idx == 0)):
                    st.markdown(item["report"])
