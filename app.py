import streamlit as st
import google.generativeai as genai
from PIL import Image
import os

# -----------------------------------------------------------------------------
# 0. 세션 상태 초기화 (텍스트 리셋 기능용)
# -----------------------------------------------------------------------------
if "seller_input" not in st.session_state:
    st.session_state.seller_input = ""

def reset_text():
    st.session_state.seller_input = ""

# -----------------------------------------------------------------------------
# 1. 페이지 설정 및 커스텀 CSS
# -----------------------------------------------------------------------------
st.set_page_config(page_title="AI 중고 시세 판독기", page_icon="🔍", layout="wide")

st.markdown("""
    <style>
    /* 전체 배경 및 폰트 색상만 유지하고, 충돌을 일으키던 버튼/박스 CSS는 제거 */
    .stApp { background-color: #F4F6F9; color: #111827; }
    h1, h2, h3 { color: #1E3A8A; font-weight: 700; }
    </style>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# 2. API 설정
# -----------------------------------------------------------------------------
st.title("🔍 AI 종합 중고매물 감정평가사")
st.markdown("**사진 업로드 또는 본문 텍스트 복사붙여넣기 중 편한 방법 하나만 사용해도 무방합니다.**")

gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
if not gemini_api_key:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

genai.configure(api_key=gemini_api_key)

# -----------------------------------------------------------------------------
# 3. 레이아웃 분할 (입력부/결과부)
# -----------------------------------------------------------------------------
col1, col2 = st.columns([1, 1.2], gap="large")

with col1:
    st.markdown("### 📥 매물 정보 입력")
    
    category = st.selectbox(
        "카테고리 선택",
        ["PC / 조립컴퓨터 / 노트북", "스마트폰 / 태블릿", "일반 가전", "가구 / 인테리어", "기타"]
    )
    
    uploaded_file = st.file_uploader("📸 매물 스크린샷 (선택 - 스샷이 있으면 글자 안 써도 됨)", type=["jpg", "jpeg", "png"])
    
    # 텍스트 입력창 (session_state의 "seller_input" 키와 연동)
    st.text_area("📝 판매글 텍스트 (선택 - 글만 복사해 넣어도 됨)", 
                 height=200, 
                 key="seller_input",
                 placeholder="예: 5600x 3070 32gb 본체 82만원에 팝니다.")
    
    # 버튼을 가로로 나란히 배치
    btn_col1, btn_col2 = st.columns([3, 1])
    with btn_col1:
        # 주요 동작이므로 파란색(primary) 적용
        analyze_btn = st.button("🚀 AI 시세 판독 시작", type="primary", use_container_width=True)
    with btn_col2:
        # 리셋 버튼
        st.button("🗑️ 리셋", on_click=reset_text, use_container_width=True)

# -----------------------------------------------------------------------------
# 4. AI 판독 로직
# -----------------------------------------------------------------------------
with col2:
    st.markdown("### 📊 AI 판독 결과 보고서")
    
    if analyze_btn:
        # 둘 다 비어있을 경우 경고
        if uploaded_file is None and not st.session_state.seller_input.strip():
            st.warning("⚠️ 사진을 업로드하거나 텍스트를 입력해 주세요. (둘 중 하나는 필수입니다)")
        else:
            with st.spinner("AI가 매물 가격과 스펙을 자동 추출하여 시세를 분석 중입니다..."):
                try:
                    # 질문자님 환경에 맞춘 모델 버전 유지
                    model = genai.GenerativeModel('gemini-3.8-flash')
                    
                    base_prompt = """
                    너는 세상에서 가장 냉정하고 정확한 중고 물품 감정평가사야. 
                    사용자가 제공한 이미지나 텍스트를 분석하여 아래 양식에 맞춰 감정 보고서를 작성해줘.
                    
                    [분석 규칙]
                    1. 이미지 속 글자나 본문 텍스트를 읽고 '판매자가 제시한 가격'을 스스로 찾아낼 것.
                    2. 제품의 정확한 모델명과 스펙을 추출하고, 출시 당시 신품가(또는 현재 최저가)를 추정할 것.
                    3. 연식, 사용감, 중고 감가상각률을 적용하여 'AI 산정 적정 중고가'를 냉정하게 도출할 것.
                    """
                    
                    if category == "PC / 조립컴퓨터 / 노트북":
                        base_prompt += """
                        [PC 카테고리 특수 규칙]
                        - 현재 메모리(RAM) 가격이 폭등하여 DDR4 16GB 신품 1장이 약 65,000원임을 중고가 산정에 반드시 반영할 것.
                        - 이 PC가 '제미나이 웹 앱 개발, 다중 엑셀 작업, 파이썬 코딩' 용도로 렉 없이 돌아가기에 충분한지(특히 32GB 램, 다코어 CPU 여부) 평가할 것.
                        """
                        
                    format_prompt = """
                    [출력 양식 (마크다운 포맷)]
                    ### 🏷️ 제품 식별 및 스펙 요약
                    (추출한 모델명, 스펙, 추정 신품가)
                    
                    ### 💰 시세 평가
                    - **판매자 제시가:** OOO 원 (AI가 자동 추출한 가격)
                    - **AI 산정 적정 중고가:** OOO 원 ~ OOO 원
                    - **가격 차이:** (적정가 대비 비싼지 싼지 명시)
                    
                    ### 💡 최종 판독 요약
                    (바가지 매물인지, 꿀매물인지, 개발 업무 용도에 적합한지 3~4줄로 명확히 결론)
                    """
                    
                    final_prompt = base_prompt + format_prompt
                    if st.session_state.seller_input:
                        final_prompt += f"\n\n[사용자가 복사해 넣은 텍스트]\n{st.session_state.seller_input}"
                    
                    # 파일 유무에 따라 API 호출 방식 변경 (이미지+텍스트 or 텍스트 단독)
                    content_to_send = [final_prompt]
                    if uploaded_file is not None:
                        image = Image.open(uploaded_file)
                        content_to_send.append(image)
                        
                    response = model.generate_content(content_to_send)
                    
                    # 텅 빈 상자 렌더링 오류 해결 (스트림릿 네이티브 박스 사용)
                    with st.container(border=True):
                        st.markdown(response.text)
                    
                except Exception as e:
                    st.error(f"오류가 발생했습니다: {str(e)}")
    else:
        st.info("좌측에 스크린샷을 올리거나 텍스트를 붙여넣은 뒤 판독 시작 버튼을 눌러주세요.")
