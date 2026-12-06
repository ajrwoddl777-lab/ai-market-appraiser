import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types
from PIL import Image
from datetime import datetime, timedelta
import io
import json
import re
import time
import urllib.parse

# 실시간 웹 검색 모듈 로드 (429 없는 무료 실시간 시세 수집용)
try:
    from duckduckgo_search import DDGS
    HAS_DDGS = True
except ImportError:
    HAS_DDGS = False

# -----------------------------------------------------------------------------
# 0. 세션 상태 초기화 및 브라우저 로컬 스토리지 복원
# -----------------------------------------------------------------------------
if "seller_input" not in st.session_state:
    st.session_state.seller_input = ""

if "uploader_key" not in st.session_state:
    st.session_state.uploader_key = 0

if "purpose_input" not in st.session_state:
    st.session_state.purpose_input = "제미나이 웹 앱 개발, 파이썬 자동화, 다중 엑셀/PDF 창 멀티태스킹 (고사양 3D 게임은 안 함)"

if "appraisal_history" not in st.session_state:
    st.session_state.appraisal_history = []

if "market_guide_history" not in st.session_state:
    st.session_state.market_guide_history = []

if "market_guide_error" not in st.session_state:
    st.session_state.market_guide_error = ""

if "refresh_days" not in st.session_state:
    st.session_state.refresh_days = 3

if "storage_synced" not in st.session_state:
    st.session_state.storage_synced = False

if "active_key_idx" not in st.session_state:
    st.session_state.active_key_idx = 0

if "is_analyzing" not in st.session_state:
    st.session_state.is_analyzing = False

if not st.session_state.storage_synced:
    if "restore_data" in st.query_params or "restore_guide" in st.query_params:
        if "restore_data" in st.query_params:
            try:
                raw_json = urllib.parse.unquote(st.query_params["restore_data"])
                restored = json.loads(raw_json)
                if isinstance(restored, list) and restored:
                    st.session_state.appraisal_history = restored
            except Exception:
                pass
        if "restore_guide" in st.query_params:
            try:
                raw_guide = urllib.parse.unquote(st.query_params["restore_guide"])
                restored_guide = json.loads(raw_guide)
                if isinstance(restored_guide, list) and restored_guide:
                    st.session_state.market_guide_history = restored_guide
                elif isinstance(restored_guide, dict) and restored_guide.get("content"):
                    st.session_state.market_guide_history = [{
                        "updated_at": restored_guide.get("updated_at", ""),
                        "content": restored_guide.get("content", ""),
                        "mode": "기존 저장본"
                    }]
            except Exception:
                pass
        st.query_params.clear()
        st.session_state.storage_synced = True
    else:
        st.session_state.storage_synced = True
        components.html("""
            <script>
            const savedHist = window.parent.localStorage.getItem('ai_market_history_v1');
            const savedGuide = window.parent.localStorage.getItem('ai_market_guide_v2') || window.parent.localStorage.getItem('ai_market_guide_v1');
            const url = new URL(window.parent.location.href);
            let needReload = false;
            if (savedHist && savedHist !== '[]' && !url.searchParams.has('restore_data')) {
                url.searchParams.set('restore_data', encodeURIComponent(savedHist));
                needReload = true;
            }
            if (savedGuide && savedGuide !== '[]' && savedGuide !== '{}' && !url.searchParams.has('restore_guide')) {
                url.searchParams.set('restore_guide', encodeURIComponent(savedGuide));
                needReload = true;
            }
            if (needReload) {
                window.parent.location.replace(url.toString());
            }
            </script>
        """, height=0, width=0)

def sync_to_local_storage():
    """보관함 및 누적 시세 기준표 히스토리를 브라우저 localStorage에 영구 기록합니다."""
    st.session_state.market_guide_history = st.session_state.market_guide_history[:30]
    encoded_hist = urllib.parse.quote(json.dumps(st.session_state.appraisal_history, ensure_ascii=False))
    encoded_guide = urllib.parse.quote(json.dumps(st.session_state.market_guide_history, ensure_ascii=False))
    components.html(f"""
        <script>
        window.parent.localStorage.setItem('ai_market_history_v1', decodeURIComponent("{encoded_hist}"));
        window.parent.localStorage.setItem('ai_market_guide_v2', decodeURIComponent("{encoded_guide}"));
        </script>
    """, height=0, width=0)

def reset_all_inputs():
    st.session_state.seller_input = ""
    st.session_state.uploader_key += 1
    st.session_state.is_analyzing = False

def trigger_analysis():
    st.session_state.is_analyzing = True

def clean_key(raw_k):
    return str(raw_k).strip().strip('"').strip("'").replace("\n", "").replace("\r", "").strip()

def get_api_key_list():
    keys = []
    multi_raw = st.secrets.get("GEMINI_API_KEYS", "")
    if multi_raw:
        if isinstance(multi_raw, list):
            for k in multi_raw:
                ck = clean_key(k)
                if ck and ck not in keys:
                    keys.append(ck)
        else:
            for k in re.split(r'[,\n]+', str(multi_raw)):
                ck = clean_key(k)
                if ck and ck not in keys:
                    keys.append(ck)
    single_raw = clean_key(st.secrets.get("GEMINI_API_KEY", ""))
    if single_raw and single_raw not in keys:
        keys.append(single_raw)
    return keys

def web_search_snippets(queries, max_results_per_query=4):
    """파이썬 DDGS로 실제 다나와·중고나라·번개장터·당근마켓 웹 검색 스니펫을 수집합니다."""
    if not HAS_DDGS:
        return ""
    collected = []
    try:
        with DDGS() as ddgs:
            for q in queries:
                try:
                    results = list(ddgs.text(q, region="kr-kr", max_results=max_results_per_query))
                    for r in results:
                        title = r.get("title", "").strip()
                        body = r.get("body", "").strip()
                        if title or body:
                            collected.append(f"- [{q}] {title}: {body}")
                except Exception:
                    continue
    except Exception:
        pass
    return "\n".join(collected[:25])

def call_gemini_with_rotation(api_keys, contents):
    """등록된 무료 API 키를 순환하며 호출하고 429/503/504를 자동 방어합니다."""
    raw_text = ""
    last_err = None
    total_keys = len(api_keys)
    start_idx = st.session_state.active_key_idx % total_keys

    for offset in range(total_keys):
        current_idx = (start_idx + offset) % total_keys
        client = genai.Client(api_key=api_keys[current_idx])
        try:
            response = client.models.generate_content(
                model='gemini-3.8-flash',
                contents=contents,
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_budget=0)
                )
            )
            raw_text = response.text
            st.session_state.active_key_idx = current_idx
            return raw_text, ""
        except Exception as api_err:
            last_err = api_err
            err_str = str(api_err)
            if any(code in err_str for code in ["429", "Quota", "quota", "400", "401", "API_KEY_INVALID"]):
                continue
            elif any(code in err_str for code in ["503", "504", "UNAVAILABLE", "Deadline"]):
                time.sleep(1.5)
                continue
            else:
                return "", err_str
    return "", str(last_err) if last_err else "모든 키 응답 실패"

@st.cache_data(ttl=604800, show_spinner=False)
def fetch_latest_market_prices(bucket_id, api_keys_tuple):
    """실제 한국 웹(다나와·중고나라·번개장터) 검색 결과와 AI를 결합해 정밀 시세 기준표를 생성합니다."""
    today_str = datetime.now().strftime("%Y년 %m월 %d일")
    year_month = datetime.now().strftime("%Y년 %m월")

    # 1단계: 파이썬으로 실제 웹 검색 데이터 수집
    market_queries = [
        f"{year_month} 라이젠 5600 5600X 5700X3D 7500F 중고 시세 중고나라 번개장터",
        f"{year_month} RTX 3060 3070 4060 4060Ti 4070 중고 시세 중고나라 번개장터",
        f"{year_month} DDR4 16GB 32GB DDR5 램 다나와 신품 최저가 중고 시세",
        f"{year_month} 조립컴퓨터 완본체 5600 3070 4060 당근마켓 중고나라 시세",
        f"{year_month} 갤럭시 S24 S25 울트라 갤럭시탭 S9 아이폰 15 프로 중고 시세"
    ]
    web_data = web_search_snippets(market_queries, max_results_per_query=4)

    guide_prompt = f"""
    기준일: {today_str}
    아래 [실시간 한국 웹 검색 시세 데이터]를 최우선 근거로 삼아, 중고 거래 감정 시 참고할 핵심 시세 기준표를 정리해 줘.
    (업자 매입가가 아닌 '개인 간 정상 실거래가 범위' 기준으로 작성, 전체 1,300자 이내 개조식)

    [실시간 한국 웹 검색 시세 데이터]
    {web_data if web_data else "웹 검색 결과 없음 - 현재 한국 중고 거래 실거래 평균 시세 적용"}

    [필수 포함 항목]
    1. PC 주요 부품 (신품 최저가 / 개인 간 정상 중고 실거래가 범위):
       - CPU: 라이젠 5600 / 5600G / 5600X / 5700X3D / 7500F / 7800X3D, 인텔 i5-12400F / 13400F / 14400F
       - 그래픽카드: RTX 3060 / 3060Ti / 3070 / 3080 / 4060 / 4060Ti / 4070 / 4070 SUPER / RX 6600 / 7600
       - 메모리(RAM): DDR4 16GB(1장) 신품·중고 시세 및 32GB(16GBx2) 기준가, DDR5 16GB/32GB 시세
       - SSD / 파워 / 조립 완본체 정상 거래가 범위
    2. 스마트폰·태블릿 주요 인기 모델 중고 실거래가:
       - 갤럭시 S23 / S24 / S25 울트라 시리즈, 갤럭시 탭 S9 / S10 시리즈, 아이폰 14 / 15 / 16 프로 시리즈
    3. 실제 시장 거래 가격 반영 핵심 원칙 3줄 요약
    """
    text, err = call_gemini_with_rotation(list(api_keys_tuple), [guide_prompt])
    if text and text.strip():
        source_tag = "🌐 웹 실거래 검색 반영" if web_data else "📊 AI 기준 시세 반영"
        return f"**[{source_tag}]**\n\n{text.strip()}", ""
    return "", err

def is_guide_expired(updated_at_str, days_interval):
    if not updated_at_str:
        return True
    try:
        last_dt = datetime.strptime(updated_at_str, "%Y-%m-%d %H:%M")
        return datetime.now() - last_dt >= timedelta(days=days_interval)
    except Exception:
        return True

def ensure_market_guide(api_keys, days_interval, force_refresh=False):
    history = st.session_state.market_guide_history
    latest_entry = history[0] if history else None
    latest_date = latest_entry.get("updated_at", "") if latest_entry else ""

    if force_refresh or is_guide_expired(latest_date, days_interval) or not latest_entry:
        if force_refresh:
            bucket_id = f"manual_{int(time.time())}"
            mode_label = "수동 웹검색 갱신"
        else:
            bucket_id = f"auto_{days_interval}d_{int(time.time() // (days_interval * 86400))}"
            mode_label = f"{days_interval}일 주기 자동"

        new_content, err_msg = fetch_latest_market_prices(bucket_id, tuple(api_keys))
        if new_content:
            now_formatted = datetime.now().strftime("%Y-%m-%d %H:%M")
            new_entry = {
                "updated_at": now_formatted,
                "content": new_content,
                "mode": mode_label
            }
            st.session_state.market_guide_history.insert(0, new_entry)
            st.session_state.market_guide_error = ""
            sync_to_local_storage()
            return new_entry, True
        else:
            st.session_state.market_guide_error = err_msg or "응답 비어 있음"
            return (latest_entry or {"updated_at": "", "content": ""}), False

    return latest_entry, True

def extract_search_keywords_from_input(api_keys, seller_text, compressed_images):
    """업로드된 이미지/텍스트에서 핀셋 시세 검색용 핵심 모델명 쿼리 2~3개를 빠르게 추출합니다."""
    if not HAS_DDGS:
        return []
    year_month = datetime.now().strftime("%Y년 %m월")
    extract_prompt = f"""
    첨부된 매물 이미지와 텍스트에서 판매 중인 모든 제품의 핵심 모델명·주요 스펙을 파악해,
    한국 중고거래(중고나라·번개장터·당근마켓) 실제 판매 시세를 웹 검색하기 위한 검색어 2~3개만 JSON 배열로 출력해 줘.
    예시: ["{year_month} 라이젠 5600G RTX 3070 본체 중고 시세", "{year_month} 아이폰 15 프로 256GB 중고 시세"]
    다른 설명 없이 오직 JSON 배열만 출력할 것.
    """
    if seller_text:
        extract_prompt += f"\n[판매글]\n{seller_text}"

    content = [extract_prompt] + compressed_images
    raw, _ = call_gemini_with_rotation(api_keys, content)
    try:
        match = re.search(r"\[.*?\]", raw, re.DOTALL)
        if match:
            queries = json.loads(match.group(0))
            if isinstance(queries, list):
                return [str(q).strip() for q in queries[:3] if str(q).strip()]
    except Exception:
        pass
    return []

def optimize_image(uploaded_file, total_count=1):
    max_size = 800 if total_count == 1 else 550
    quality = 80 if total_count == 1 else 72
    
    img = Image.open(uploaded_file)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    buf.seek(0)
    return Image.open(buf)

def extract_summary_list(raw_text):
    pattern = r"```json\s*(\[.*?\]|\{.*?\})\s*```"
    match = re.search(pattern, raw_text, re.DOTALL)
    summary_list = []
    clean_report = raw_text
    if match:
        clean_report = re.sub(pattern, "", raw_text, flags=re.DOTALL).strip()
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, list):
                summary_list = parsed
            elif isinstance(parsed, dict):
                summary_list = [parsed]
        except Exception:
            pass
    return clean_report, summary_list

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
    .analyzing-banner {
        background-color: #EFF6FF;
        border: 2px solid #2563EB;
        border-radius: 10px;
        padding: 16px 20px;
        color: #1E3A8A;
        font-size: 16px;
        font-weight: 700;
        margin-bottom: 14px;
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
# 2. API 설정, 다중 키 로드 및 주기적 시세 설정 바
# -----------------------------------------------------------------------------
api_keys = get_api_key_list()
if not api_keys:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEYS' 또는 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

st.title("🔍 AI 종합 중고매물 감정평가사")

if not HAS_DDGS:
    st.warning("⚠️ `requirements.txt`에 `duckduckgo-search`가 아직 반영되지 않았습니다. 깃허브 `requirements.txt`에 `duckduckgo-search`를 추가하시면 실시간 웹 시세 수집이 활성화됩니다.")

guide_hist = st.session_state.market_guide_history
latest_guide = guide_hist[0] if guide_hist else None

# 상단 상태 및 시세 갱신 주기 설정 바
top_col1, top_col2, top_col3 = st.columns([2.2, 1.3, 1.1])
with top_col1:
    updated_label = latest_guide["updated_at"] if latest_guide else "미수집 (우측 버튼 또는 첫 판독 시 수집)"
    st.markdown(f"**연결된 무료 키: {len(api_keys)}개 순환 중 | 📅 최신 시세 기준: `{updated_label}` (누적 {len(guide_hist)}건)**")

with top_col2:
    cycle_options = {
        "1일 (24시간마다 갱신)": 1,
        "2일마다 시세 갱신": 2,
        "3일마다 시세 갱신 (추천)": 3,
        "5일마다 시세 갱신": 5,
        "7일 (1주일마다 갱신)": 7
    }
    selected_cycle_label = st.selectbox(
        "시세 자동 갱신 주기",
        list(cycle_options.keys()),
        index=2,
        label_visibility="collapsed"
    )
    st.session_state.refresh_days = cycle_options[selected_cycle_label]

with top_col3:
    manual_refresh_btn = st.button("🔄 지금 시세 갱신", use_container_width=True, disabled=st.session_state.is_analyzing)

if manual_refresh_btn:
    with st.spinner("실제 웹 거래 시세를 검색해 누적 저장하고 있습니다... (약 5~8초)"):
        _, success = ensure_market_guide(api_keys, st.session_state.refresh_days, force_refresh=True)
        if success:
            st.toast("✅ 실제 웹 검색 기반 시세 기준표가 누적 저장되었습니다!")
            st.rerun()
        else:
            err_detail = st.session_state.market_guide_error
            st.error(f"⚠️ 시세 기준표 수집에 실패했습니다. (원인: {err_detail[:150]})")

# 누적된 모든 시세 기준표 열람 및 백업 박스
expander_title = (
    f"📈 누적 시세 기준표 히스토리 보기 (총 {len(guide_hist)}건 저장됨 | 최신: {latest_guide['updated_at']})"
    if guide_hist
    else "📈 누적 시세 기준표 히스토리 보기 (아직 수집 전 - 우측 '지금 시세 갱신'을 눌러주세요)"
)
with st.expander(expander_title, expanded=False):
    if guide_hist:
        g_col1, g_col2, g_col3 = st.columns([2.5, 1, 0.8])
        with g_col1:
            guide_labels = [
                f"#{len(guide_hist)-i} | {item['updated_at']} ({item.get('mode', '갱신')})"
                for i, item in enumerate(guide_hist)
            ]
            selected_guide_idx = st.selectbox(
                "열람할 기준일 선택",
                range(len(guide_hist)),
                format_func=lambda idx: guide_labels[idx],
                label_visibility="collapsed"
            )
        with g_col2:
            guide_backup_json = json.dumps(guide_hist, ensure_ascii=False, indent=2)
            st.download_button(
                label="💾 시세표 백업 (.json)",
                data=guide_backup_json,
                file_name=f"market_price_guides_{datetime.now().strftime('%Y%m%d')}.json",
                mime="application/json",
                use_container_width=True
            )
        with g_col3:
            if st.button("🗑️ 선택 삭제", use_container_width=True):
                st.session_state.market_guide_history.pop(selected_guide_idx)
                sync_to_local_storage()
                st.rerun()

        st.markdown(guide_hist[selected_guide_idx]["content"])
    else:
        st.info("아직 저장된 시세 기준표가 없습니다. 상단 우측의 **[🔄 지금 시세 갱신]** 버튼을 누르거나 매물 판독을 실행하면 날짜별로 계속 누적 저장됩니다.")
        if st.session_state.market_guide_error:
            st.caption(f"최근 수집 실패 로그: {st.session_state.market_guide_error}")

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
        "📸 매물 스크린샷 (여러 매물 동시 업로드 가능)",
        type=["jpg", "jpeg", "png"],
        accept_multiple_files=True,
        key=f"uploader_{st.session_state.uploader_key}"
    )
    
    if uploaded_files:
        st.caption(f"✅ 총 {len(uploaded_files)}장의 이미지가 선택되었습니다. (서로 다른 매물이면 각각 전부 판독)")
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
        btn_label = "⏳ 실제 웹 시세 대조 판독 중..." if st.session_state.is_analyzing else "🚀 AI 시세 판독 시작"
        st.button(
            btn_label,
            type="primary",
            use_container_width=True,
            disabled=st.session_state.is_analyzing,
            on_click=trigger_analysis
        )
    with btn_col2:
        st.button("🗑️ 전체 리셋", on_click=reset_all_inputs, use_container_width=True)

with col2:
    st.markdown('<div id="result-scroll-anchor"></div>', unsafe_allow_html=True)

    tab_result, tab_history = st.tabs([
        "📊 AI 판독 결과 보고서",
        f"🗂️ 판독 기록 보관함 ({len(st.session_state.appraisal_history)})"
    ])
    
    with tab_result:
        if st.session_state.is_analyzing:
            components.html("""
                <script>
                const anchor = window.parent.document.getElementById('result-scroll-anchor');
                if (anchor) {
                    anchor.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }
                </script>
            """, height=0, width=0)

            if not uploaded_files and not st.session_state.seller_input.strip():
                st.session_state.is_analyzing = False
                st.warning("⚠️ 사진을 업로드하거나 텍스트를 입력해 주세요. (둘 중 하나는 필수입니다)")
            else:
                st.markdown("""
                    <div class="analyzing-banner">
                        🌐 1단계: 매물 모델명 추출 → 2단계: 오늘자 실제 중고 시세 웹 검색 → 3단계: 정밀 감정 중...
                    </div>
                """, unsafe_allow_html=True)

                with st.spinner("실제 시장 호가와 스펙을 교차 검증하고 있습니다..."):
                    try:
                        # 1. 주기적 시세 기준표 확인 및 자동 갱신
                        current_guide, _ = ensure_market_guide(api_keys, st.session_state.refresh_days, force_refresh=False)
                        guide_text = current_guide.get("content", "")
                        guide_date = current_guide.get("updated_at", "기본 기준")

                        # 2. 이미지 압축 준비
                        compressed_imgs = []
                        if uploaded_files:
                            total_imgs = len(uploaded_files)
                            for file in uploaded_files:
                                compressed_imgs.append(optimize_image(file, total_count=total_imgs))

                        # 3. 해당 매물 모델명 핀셋 추출 후 실제 웹 시세 즉시 검색
                        pinpoint_queries = extract_search_keywords_from_input(
                            api_keys, st.session_state.seller_input, compressed_imgs
                        )
                        live_pinpoint_data = web_search_snippets(pinpoint_queries, max_results_per_query=4) if pinpoint_queries else ""

                        purpose_text = st.session_state.purpose_input.strip() or "일반적인 실사용 및 가성비 기준"
                        
                        base_prompt = f"""
                        너는 실전 중고 거래 시장(당근마켓·중고나라·번개장터·다나와)의 실제 거래가를 정확히 꿰뚫고 있는 현실적이고 공정한 중고 물품 감정평가사야.
                        사용자의 구매 목적: [{purpose_text}]
                        
                        [1. 누적 시장 시세 기준표 (수집일시: {guide_date})]
                        {guide_text if guide_text else "한국 중고 거래 실거래 평균 시세 적용"}

                        [2. 이 매물 모델의 오늘자 실제 웹 검색 시세 데이터]
                        {live_pinpoint_data if live_pinpoint_data else "상단 기준표 및 현재 한국 개인 간 실거래가 평균 기준 적용"}

                        [매우 중요한 감정 원칙 - 현실적인 실거래가 반영]
                        - 절대 업자 매입가나 비현실적인 최저가 기준으로 정상적인 매물을 무조건 '바가지'로 몰아가지 마!
                        - 실제 당근마켓·중고나라·번개장터에서 개인 간에 정상 거래되는 시세 범위(±5~7% 직거래 호가 여유 포함)를 '적정 중고가'로 산정할 것.
                        - 조립PC 완본체의 경우 단순 부품 최저가 합산 외에 케이스·쿨러·파워·조립 완성도와 상태 가치를 현실적으로 반영할 것.
                        - 제시가가 적정 실거래가 범위 안에 들어오면 '적정 시세(구매 추천)', 적정가보다 저렴하면 '꿀매물', 적정가 상단보다 10% 이상 높을 때만 '다소 비쌈(네고 권장)'으로 공정하게 판정할 것.
                        
                        [다중 이미지 판독 규칙]
                        - 사용자가 여러 장의 이미지를 올렸을 때, 판매자 닉네임·가격·제품이 서로 다른 '별개의 매물들'이라면 절대 1개만 분석하고 나머지를 생략하지 마!
                        - 반드시 올라온 **모든 매물(1번 매물, 2번 매물, 3번 매물...)** 각각에 대해 아래 양식대로 개별 감정 보고서를 전부 작성해 줘.
                        - 반대로 여러 장이 '동일한 1개 매물의 상세 사진들'일 경우에만 1개의 통합 보고서로 작성해 줘.
                        """
                        
                        if category == "PC / 조립컴퓨터 / 노트북":
                            base_prompt += """
                            [PC 특수 규칙]
                            - 위 실시간 웹 검색 시세 및 기준표의 CPU·GPU·RAM 시세를 최우선으로 반영할 것.
                            - 개발/다중 작업용 32GB 램 충족 여부, CPU·SSD·파워 구성을 객관적으로 평가할 것.
                            """
                            
                        format_prompt = """
                        [출력 양식 (서로 다른 매물이 여러 개면 매물마다 구분선 --- 을 넣고 아래 양식을 반복 출력할 것)]
                        ### 🏷️ [매물 번호/판매자명] 제품 식별 및 스펙 요약
                        - (모델명 / 핵심 스펙 / 상태 특이사항 / 신품가 및 부품별 실거래 가치)
                        
                        ### 💰 실거래 시세 평가
                        - **판매자 제시가:** OOO 원
                        - **실제 시장 적정 중고가:** OOO 원 ~ OOO 원 (당근·중고나라·번개장터 실거래 기준)
                        - **가격 판정:** (꿀매물 / 적정 시세 / 네고 권장 / 고가 매물 중 명확히 표기 및 차액 설명)
                        
                        ### 💡 구매 목적 적합성 및 최종 판독
                        (실거래가 대비 메리트 및 지정된 구매 목적 적합성 2~3줄 핵심 결론)
                        
                        ### 💬 당근 채팅 네고 멘트
                        > (적정 시세라면 쿨거래 인사 멘트, 네고가 필요하면 정중한 가격 조율 문구 2줄 이내)
                        
                        ### ✅ 직거래 필수 체크리스트
                        - (핵심 점검 항목 3가지)
                        
                        [필수 추가 데이터 - 보고서 맨 마지막에 판독한 모든 매물 수만큼 JSON 배열로 반드시 포함할 것]
                        ```json
                        [
                          {
                            "item_name": "판매자명/핵심스펙 18자 이내",
                            "seller_price": "90만원",
                            "fair_price": "75~80만원",
                            "fit": "적합 또는 부적합",
                            "score": 82,
                            "one_line": "한줄 핵심 평가 20자 이내"
                          }
                        ]
                        ```
                        """
                        
                        final_prompt = base_prompt + format_prompt
                        if st.session_state.seller_input:
                            final_prompt += f"\n\n[판매글 텍스트]\n{st.session_state.seller_input}"
                        
                        content_to_send = [final_prompt] + compressed_imgs
                        raw_text, err_msg = call_gemini_with_rotation(api_keys, content_to_send)
                        
                        if not raw_text:
                            raise Exception(f"등록된 {len(api_keys)}개의 API 키를 모두 시도했으나 실패했습니다. ({err_msg})")
                        
                        if raw_text and raw_text.strip():
                            report_text, summary_list = extract_summary_list(raw_text)
                            
                            now_str = datetime.now().strftime("%m/%d %H:%M")
                            if summary_list:
                                split_sections = re.split(r'\n---+\n', report_text.strip())
                                for idx, s_item in enumerate(reversed(summary_list)):
                                    orig_idx = len(summary_list) - 1 - idx
                                    sec_report = split_sections[orig_idx] if len(split_sections) == len(summary_list) else report_text
                                    st.session_state.appraisal_history.insert(0, {
                                        "time": now_str,
                                        "category": category,
                                        "title": s_item.get("item_name", f"매물 {orig_idx+1}"),
                                        "report": sec_report,
                                        "summary": s_item
                                    })
                            else:
                                fallback_title = st.session_state.seller_input.strip().splitlines()[0][:35] if st.session_state.seller_input.strip() else (uploaded_files[0].name if uploaded_files else "매물")
                                st.session_state.appraisal_history.insert(0, {
                                    "time": now_str,
                                    "category": category,
                                    "title": fallback_title,
                                    "report": report_text,
                                    "summary": {
                                        "item_name": fallback_title,
                                        "seller_price": "-",
                                        "fair_price": "-",
                                        "fit": "-",
                                        "score": 0,
                                        "one_line": "상세 보고서 참조"
                                    }
                                })
                            sync_to_local_storage()
                            st.session_state.is_analyzing = False
                            st.rerun()
                        else:
                            st.session_state.is_analyzing = False
                            st.warning("⚠️ AI 응답이 비어 있습니다. 다시 한 번 판독 시작을 눌러주세요.")
                            
                    except Exception as e:
                        st.session_state.is_analyzing = False
                        st.error(f"판독 중 오류가 발생했습니다: {str(e)}")
        else:
            if st.session_state.appraisal_history:
                latest_item = st.session_state.appraisal_history[0]
                st.caption(f"🕒 최근 판독 완료 ({latest_item['time']} | {latest_item['category']})")
                with st.container(border=True):
                    st.markdown(latest_item["report"])
            else:
                st.info("좌측에 스크린샷을 올리거나 텍스트를 붙여넣은 뒤 판독 시작 버튼을 눌러주세요.")

    with tab_history:
        if not st.session_state.appraisal_history:
            st.info("아직 판독한 매물 기록이 없습니다. 매물을 감정하면 브라우저에 자동 영구 저장됩니다.")
        else:
            search_col1, search_col2, search_col3 = st.columns([2, 1.3, 1])
            with search_col1:
                search_kw = st.text_input("🔎 보관함 즉시 검색", placeholder="예: 5600X, 3070, 32GB...", label_visibility="collapsed")
            with search_col2:
                sort_opt = st.selectbox("정렬", ["최신순", "가성비 점수순"], label_visibility="collapsed")
            with search_col3:
                if st.button("🧹 전체 삭제", use_container_width=True):
                    st.session_state.appraisal_history = []
                    sync_to_local_storage()
                    st.rerun()

            filtered_list = st.session_state.appraisal_history
            if search_kw.strip():
                kw = search_kw.strip().lower()
                filtered_list = [
                    item for item in filtered_list
                    if kw in item["title"].lower() or kw in item["report"].lower() or kw in item["summary"].get("item_name", "").lower()
                ]

            if sort_opt == "가성비 점수순":
                filtered_list = sorted(filtered_list, key=lambda x: x["summary"].get("score", 0), reverse=True)

            if filtered_list:
                st.markdown("#### 🏆 저장된 매물 0초 즉시 비교표")
                table_rows = []
                for idx, item in enumerate(filtered_list, 1):
                    s = item["summary"]
                    table_rows.append({
                        "No": idx,
                        "매물 요약": s.get("item_name", item["title"]),
                        "제시가": s.get("seller_price", "-"),
                        "AI 적정가": s.get("fair_price", "-"),
                        "목적 적합": s.get("fit", "-"),
                        "점수": f"{s.get('score', 0)}점",
                        "한줄평": s.get("one_line", "-")
                    })
                st.dataframe(table_rows, use_container_width=True, hide_index=True)

                st.markdown("#### 📋 개별 상세 보고서")
                for idx, item in enumerate(filtered_list):
                    s = item["summary"]
                    label = f"[{item['time']}] {s.get('item_name', item['title'])} | 제시: {s.get('seller_price', '-')} → 적정: {s.get('fair_price', '-')} ({s.get('score', 0)}점)"
                    with st.expander(label, expanded=(idx == 0)):
                        st.markdown(item["report"])
            else:
                st.warning("검색어와 일치하는 판독 기록이 없습니다.")

        st.divider()
        bk_col1, bk_col2 = st.columns(2)
        with bk_col1:
            if st.session_state.appraisal_history:
                backup_json = json.dumps(st.session_state.appraisal_history, ensure_ascii=False, indent=2)
                st.download_button(
                    label="💾 기록 파일 백업 (.json)",
                    data=backup_json,
                    file_name=f"market_history_{datetime.now().strftime('%Y%m%d')}.json",
                    mime="application/json",
                    use_container_width=True
                )
        with bk_col2:
            uploaded_backup = st.file_uploader("📂 백업 파일 불러오기", type=["json"], label_visibility="collapsed")
            if uploaded_backup is not None:
                try:
                    loaded_data = json.load(uploaded_backup)
                    if isinstance(loaded_data, list):
                        st.session_state.appraisal_history = loaded_data
                        sync_to_local_storage()
                        st.success("백업 기록을 복원했습니다.")
                        st.rerun()
                except Exception:
                    st.error("올바른 JSON 백업 파일이 아닙니다.")
