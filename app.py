import streamlit as st
import google.generativeai as genai
from PIL import Image
import os

# -----------------------------------------------------------------------------
# 1. 페이지 설정 및 커스텀 CSS (맛집 지도 대시보드 테마 적용)
# -----------------------------------------------------------------------------
st.set_page_config(page_title="AI 중고 시세 판독기", page_icon="🔍", layout="wide")

st.markdown("""
    <style>
    /* 전체 배경 및 폰트 색상 */
    .stApp {
        background-color: #F4F6F9;
        color: #111827;
    }
    /* 카드형 컨테이너 스타일 */
    .report-card {
        background-color: #FFFFFF;
        padding: 25px;
        border-radius: 12px;
        box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
        border-left: 5px solid #1E3A8A;
        margin-bottom: 20px;
    }
    .warning-card {
        border-left: 5px solid #EA580C;
    }
    /* 헤더 스타일 */
    h1, h2, h3 {
        color: #1E3A8A;
        font-weight: 700;
    }
    /* 터치 친화적 버튼 */
    .stButton>button {
        width: 100%;
        border-radius: 8px;
        height: 50px;
        font-size: 18px;
        font-weight: bold;
        background-color: #1E3A8A;
        color: white;
    }
    .stButton>button:hover {
        background-color: #152C69;
    }
    </style>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# 2. 메인 타이틀 및 API 키 설정
# -----------------------------------------------------------------------------
st.title("🔍 AI 종합 중고매물 감정평가사")
st.markdown("**당근마켓 등 중고 거래 플랫폼의 캡처 화면과 본문을 분석해 바가지 매물을 필터링합니다.**")

# Streamlit Cloud의 Secrets에서 API 키를 가져옵니다.
gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
if not gemini_api_key:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

genai.configure(api_key=gemini_api_key)

# -----------------------------------------------------------------------------
# 3. 레이아웃 분할 (좌측: 입력부 / 우측: 판독 결과)
# -----------------------------------------------------------------------------
col1, col2 = st.columns([1, 1.2], gap="large")

with col1:
    st.markdown("### 📥 매물 정보 입력")
    
    # 가상 키보드 팝업을 방지하기 위해 텍스트 입력 대신 Selectbox/Radio 사용
    category = st.selectbox(
        "카테고리 선택",
        ["PC / 조립컴퓨터 / 노트북", "스마트폰 / 태블릿", "일반 가전", "가구 / 인테리어", "기타"],
        help="PC 카테고리 선택 시 메모리 가격 폭등 등 특수 시세가 반영됩니다."
    )
    
    uploaded_file = st.file_uploader("매물 스크린샷 또는 사진 업로드 (필수)", type=["jpg", "jpeg", "png"])
    
    seller_price = st.number_input("판매자 제시 가격 (원)", min_value=0, step=10000, format="%d")
    
    seller_text = st.text_area("판매글 본문 텍스트 (선택 사항)", height=150, placeholder="판매자가 작성한 스펙, 사용 기간, 제품 상태 등을 복사해서 붙여넣어 주세요.")
    
    analyze_btn = st.button("🚀 AI 시세 판독 시작")

# -----------------------------------------------------------------------------
# 4. AI 판독 로직 및 프롬프트 엔지니어링
# -----------------------------------------------------------------------------
with col2:
    st.markdown("### 📊 AI 판독 결과 보고서")
    
    if analyze_btn:
        if uploaded_file is None:
            st.warning("⚠️ 매물 사진이나 스크린샷을 먼저 업로드해 주세요.")
        elif seller_price == 0:
            st.warning("⚠️ 판매자가 제시한 가격을 입력해 주세요.")
        else:
            with st.spinner("AI가 매물의 스펙과 현재 시장 시세를 분석 중입니다..."):
                try:
                    # 이미지 객체 변환
                    image = Image.open(uploaded_file)
                    
                    # Gemini 1.5 Flash 모델 로드 (비전+텍스트 혼합 처리에 최적화)
                    model = genai.GenerativeModel('gemini-1.5-flash')
                    
                    # 카테고리별 맞춤형 프롬프트 생성
                    base_prompt = f"""
                    너는 세상에서 가장 냉정하고 정확한 중고 물품 감정평가사야. 
                    사용자가 업로드한 이미지와 텍스트를 분석하여 아래 양식에 맞춰 감정 보고서를 작성해줘.
                    판매자가 제시한 가격은 {seller_price:,}원이야.
                    
                    [분석 규칙]
                    1. 이미지와 본문을 통해 정확한 모델명과 스펙을 추출할 것.
                    2. 해당 제품의 출시 당시 신품가(또는 현재 신품 최저가)를 추정할 것.
                    3. 연식, 사용감, 중고 시장의 일반적인 감가상각률을 적용하여 'AI 산정 적정 중고가'를 냉정하게 도출할 것.
                    """
                    
                    # PC 카테고리일 경우 질문자님의 특수 조건(32GB, 최근 램값 폭등) 주입
                    if category == "PC / 조립컴퓨터 / 노트북":
                        base_prompt += """
                        [PC 카테고리 특수 규칙]
                        - 현재 메모리(RAM) 가격이 크게 폭등하여 DDR4 16GB 신품 1장이 약 65,000원임을 중고가 산정에 반드시 반영할 것.
                        - 이 PC가 '제미나이 웹 앱 개발, 다중 엑셀 작업, 파이썬 코딩' 용도로 렉 없이 돌아가기에 충분한지(특히 32GB 램, 다코어 CPU 여부) 평가에 포함할 것.
                        - 부품별 중고가를 합산하여 최종 적정가를 도출할 것.
                        """
                        
                    format_prompt = """
                    [출력 양식 (반드시 마크다운 포맷으로 작성할 것)]
                    ### 🏷️ 제품 식별 및 스펙 요약
                    (여기에 추출한 정확한 모델명, 주요 스펙, 추정 신품가 작성)
                    
                    ### 💰 시세 평가
                    - **AI 산정 적정 중고가:** OOO 원 ~ OOO 원
                    - **판매자 제시가:** OOO 원
                    - **가격 차이:** (적정가 대비 비싼지 싼지 명시)
                    
                    ### 💡 팩트 체크 및 최종 판독 요약
                    (바가지 매물인지, 구매할 만한 꿀매물인지, 용도에 적합한지 3~4줄로 명확히 결론을 내려줄 것)
                    """
                    
                    final_prompt = base_prompt + format_prompt
                    if seller_text:
                        final_prompt += f"\n\n[판매자 본문 내용]\n{seller_text}"
                        
                    # AI 호출 (이미지와 텍스트 동시 전달)
                    response = model.generate_content([final_prompt, image])
                    
                    # 결과 출력 (시각적 컨테이너 적용)
                    st.markdown('<div class="report-card">', unsafe_allow_html=True)
                    st.markdown(response.text)
                    st.markdown('</div>', unsafe_allow_html=True)
                    
                except Exception as e:
                    st.error(f"오류가 발생했습니다: {str(e)}")
    else:
        st.info("좌측에 매물 정보를 입력하고 판독 시작 버튼을 눌러주세요.")
