import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types
from PIL import Image
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import json
import re
import time
import urllib.parse
import urllib.request
import urllib.error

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
            const savedGuide = window.parent.localStorage.getItem('ai_market_guide_v3');
            const url = new URL(window.parent.location.href);
            let needReload = false;
            if (savedHist && savedHist !== '[]' && !url.searchParams.has('restore_data')) {
                url.searchParams.set('restore_data', encodeURIComponent(savedHist));
                needReload = true;
            }
            if (savedGuide && savedGuide !== '[]' && !url.searchParams.has('restore_guide')) {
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
        window.parent.localStorage.setItem('ai_market_guide_v3', decodeURIComponent("{encoded_guide}"));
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

def get_naver_credentials():
    cid = clean_key(st.secrets.get("NAVER_CLIENT_ID", ""))
    csec = clean_key(st.secrets.get("NAVER_CLIENT_SECRET", ""))
    return cid, csec

def strip_html(text):
    return re.sub(r'<[^>]+>', '', str(text)).replace("&quot;", '"').replace("&amp;", "&").strip()

# -----------------------------------------------------------------------------
# NAVER API HUB 병렬 고속 조회 엔진 (naverapihub.apigw.ntruss.com/search/v1/{endpoint})
# -----------------------------------------------------------------------------
def call_naver_api(endpoint, query, client_id, client_secret, display=4, sort=None):
    """NAVER API HUB 공식 규격(GET https://naverapihub.apigw.ntruss.com/search/v1/{endpoint})으로 고속 호출합니다."""
    if not client_id or not client_secret:
        return [], "키 미설정"
    enc_q = urllib.parse.quote(query)
    url = f"https://naverapihub.apigw.ntruss.com/search/v1/{endpoint}?query={enc_q}&display={display}"
    if sort:
        url += f"&sort={sort}"

    req = urllib.request.Request(url)
    req.add_header("X-NCP-APIGW-API-KEY-ID", client_id)
    req.add_header("X-NCP-APIGW-API-KEY", client_secret)

    try:
        with urllib.request.urlopen(req, timeout=2.5) as res:
            data = json.loads(res.read().decode("utf-8"))
            return data.get("items", []), ""
    except urllib.error.HTTPError as he:
        err_body = ""
        try:
            err_body = he.read().decode("utf-8")[:150]
        except Exception:
            pass
        return [], f"HTTP {he.code}: {err_body or he.reason}"
    except Exception as e:
        return [], str(e)

def query_naver_web_prices(query, client_id, client_secret, display=3):
    """웹문서(webkr) API에서 다나와·네이버 가격비교·컴퓨존 실제 신품 최저가 스니펫을 조회합니다."""
    items, err = call_naver_api("webkr", query, client_id, client_secret, display=display)
    results = []
    for item in items:
        title = strip_html(item.get("title", ""))
        desc = strip_html(item.get("description", ""))
        if title or desc:
            results.append(f"[웹/다나와] {title} — {desc[:110]}")
    return results, err

def query_naver_cafe_used(query, client_id, client_secret, display=3):
    """카페글(cafearticle) API에서 중고나라 등 실제 개인 간 중고 판매 게시글 가격 스니펫을 조회합니다."""
    items, err = call_naver_api("cafearticle", query, client_id, client_secret, display=display, sort="date")
    results = []
    for item in items:
        title = strip_html(item.get("title", ""))
        desc = strip_html(item.get("description", ""))
        cafe = strip_html(item.get("cafename", ""))
        results.append(f"[{cafe}] {title} — {desc[:95]}")
    return results, err

def collect_verified_naver_market_data(client_id, client_secret):
    """주요 PC 부품 및 모바일 기기의 다나와 웹 신품가와 중고나라 실거래 시세를 병렬로 1~2초 만에 일괄 수집합니다."""
    if not client_id or not client_secret:
        return "", "네이버 API 키가 등록되지 않았습니다."

    web_targets = [
        "다나와 삼성전자 DDR5-5600 16GB 최저가",
        "다나와 삼성전자 DDR4-3200 16GB 최저가",
        "다나와 AMD 라이젠5 5600 최저가",
        "다나와 AMD 라이젠5 7500F 최저가",
        "다나와 지포스 RTX 4060 8GB 최저가",
        "다나와 지포스 RTX 4060 Ti 최저가",
        "다나와 지포스 RTX 4070 SUPER 최저가",
        "다나와 삼성전자 1TB NVMe SSD 최저가"
    ]

    cafe_targets = [
        "중고나라 라이젠 5600G RTX 3070 본체",
        "중고나라 라이젠 5600X RTX 3070 본체",
        "중고나라 RTX 3070 그래픽카드 판매",
        "중고나라 갤럭시 S24 울트라 256GB 판매",
        "중고나라 갤럭시탭 S9 울트라 판매"
    ]

    web_results_map = {}
    cafe_results_map = {}
    last_err = ""

    with ThreadPoolExecutor(max_workers=8) as executor:
        future_map = {}
        for wq in web_targets:
            fut = executor.submit(query_naver_web_prices, wq, client_id, client_secret, 2)
            future_map[fut] = ("web", wq)
        for cq in cafe_targets:
            fut = executor.submit(query_naver_cafe_used, cq, client_id, client_secret, 3)
            future_map[fut] = ("cafe", cq)

        for fut in as_completed(future_map):
            kind, q_str = future_map[fut]
            try:
                items, err = fut.result()
                if err:
                    last_err = err
                if kind == "web":
                    web_results_map[q_str] = items
                else:
                    cafe_results_map[q_str] = items
            except Exception as ex:
                last_err = str(ex)

    lines = ["### [1] 다나와·웹문서 실제 신품 최저가 검색 데이터"]
    success_count = 0
    for wq in web_targets:
        for wi in web_results_map.get(wq, []):
            success_count += 1
            lines.append(f"- {wi}")

    lines.append("\n### [2] 네이버 카페(중고나라 등) 최신 실거래 매물 호가 데이터")
    for cq in cafe_targets:
        for ci in cafe_results_map.get(cq, []):
            success_count += 1
            lines.append(f"- {ci}")

    if success_count == 0:
        return "", f"네이버 API 호출 결과가 없습니다. (상세 오류: {last_err})"
    return "\n".join(lines), ""

def call_gemini_with_rotation(api_keys, contents, max_output_tokens=2200):
    raw_text = ""
    last_err = None
    total_keys = len(api_keys)
    start_idx = st.session_state.active_key_idx % total_keys

    for offset in range(total_keys):
        current_idx = (start_idx + offset) % total_keys
        client = genai.Client(api_key=api_keys[current_idx])
        try:
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=contents,
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                    max_output_tokens=max_output_tokens
                )
            )
            raw_text = response.text
            st.session_state.active_key_idx = current_idx
            return raw_text, ""
        except Exception as api_err:
            last_err = api_err
            err_str = str(api_err)
            if any(code in err_str for code in ["429", "Quota", "quota", "401", "API_KEY_INVALID"]):
                continue
            elif any(code in err_str for code in ["503", "504", "UNAVAILABLE", "Deadline"]):
                time.sleep(0.5)
                continue
            else:
                return "", err_str
    return "", str(last_err) if last_err else "모든 키 응답 실패"

@st.cache_data(ttl=604800, show_spinner=False)
def fetch_latest_market_prices(bucket_id, api_keys_tuple, naver_id, naver_secret):
    """네이버 API HUB 실측 검색 데이터만을 근거로 시세 기준표를 생성합니다."""
    today_str = datetime.now().strftime("%Y년 %m월 %d일")
    verified_naver_data, naver_err = collect_verified_naver_market_data(naver_id, naver_secret)

    if not verified_naver_data:
        return "", naver_err or "네이버 API 키(`NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`) 확인 필요"

    guide_prompt = f"""
    기준일: {today_str}
    아래는 방금 네이버 API HUB(다나와 웹문서 신품 최저가 + 네이버 카페 중고나라 실거래 매물)에서 실측 수집한 실제 데이터야.

    [네이버 API HUB 실측 데이터]
    {verified_naver_data}

    [절대 규칙 - 거짓 시세 생성 금지]
    - 반드시 위 [네이버 API HUB 실측 데이터]에 적힌 실제 신품 최저가 숫자와 중고나라 실매물 호가를 기준으로 정리할 것!
    - 절대 과거 옛날 가격(예: DDR5 16GB가 4~5만 원이라는 식의 옛날 기억)을 지어내지 말 것!
    - 위 실측 데이터에 나온 신품 최저가를 먼저 정확히 표기하고, 그 신품가 대비 적정 중고 실거래가 범위(신품가의 65%~80% 수준 및 중고나라 실매물 호가 반영)를 깔끔하게 정리해 줘. (전체 1,400자 이내)
    """
    text, err = call_gemini_with_rotation(list(api_keys_tuple), [guide_prompt], max_output_tokens=1500)
    if text and text.strip():
        return f"**[🟢 네이버 API HUB(다나와·중고나라) 실측 반영 완료]**\n\n{text.strip()}", ""
    return "", err

def is_guide_expired(updated_at_str, days_interval):
    if not updated_at_str:
        return True
    try:
        last_dt = datetime.strptime(updated_at_str, "%Y-%m-%d %H:%M")
        return datetime.now() - last_dt >= timedelta(days=days_interval)
    except Exception:
        return True

def ensure_market_guide(api_keys, naver_id, naver_secret, days_interval, force_refresh=False):
    history = st.session_state.market_guide_history
    latest_entry = history[0] if history else None
    latest_date = latest_entry.get("updated_at", "") if latest_entry else ""

    if force_refresh or is_guide_expired(latest_date, days_interval) or not latest_entry:
        if force_refresh:
            bucket_id = f"manual_{int(time.time())}"
            mode_label = "수동 네이버 실측 갱신"
        else:
            bucket_id = f"auto_{days_interval}d_{int(time.time() // (days_interval * 86400))}"
            mode_label = f"{days_interval}일 주기 자동"

        new_content, err_msg = fetch_latest_market_prices(bucket_id, tuple(api_keys), naver_id, naver_secret)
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
            st.session_state.market_guide_error = err_msg or "네이버 실측 데이터 수집 실패"
            return (latest_entry or {"updated_at": "", "content": ""}), False

    return latest_entry, True

def pinpoint_naver_live_check(api_keys, naver_id, naver_secret, seller_text, tiny_images):
    """경량 이미지로 제품명만 1초 만에 뽑아 다나와·중고나라 API 5건을 병렬 동시 조회합니다."""
    if not naver_id or not naver_secret:
        return "", ""

    extract_prompt = """
    매물 이미지와 판매글에서 핵심 제품/부품명(최대 3개)만 추출해 JSON으로 답해 줘.
    {"web_queries": ["다나와 모델명1 최저가", "다나와 모델명2 최저가"], "used_queries": ["중고나라 모델명1", "중고나라 모델명2"]}
    JSON만 출력할 것.
    """
    if seller_text:
        extract_prompt += f"\n[판매글]\n{seller_text[:500]}"

    raw, extract_err = call_gemini_with_rotation(api_keys, [extract_prompt] + tiny_images, max_output_tokens=250)
    if extract_err:
        return "", extract_err

    web_qs, used_qs = [], []
    try:
        match = re.search(r"\{.*?\}", raw, re.DOTALL)
        if match:
            parsed = json.loads(match.group(0))
            web_qs = [str(x) for x in parsed.get("web_queries", [])[:3] if x]
            used_qs = [str(x) for x in parsed.get("used_queries", [])[:2] if x]
    except Exception:
        pass

    if not web_qs and not used_qs:
        return "", ""

    live_lines = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {}
        for wq in web_qs:
            futures[executor.submit(query_naver_web_prices, wq, naver_id, naver_secret, 2)] = "web"
        for uq in used_qs:
            futures[executor.submit(query_naver_cafe_used, uq, naver_id, naver_secret, 3)] = "used"

        for fut in as_completed(futures):
            kind = futures[fut]
            try:
                items, _ = fut.result()
                for it in items:
                    if kind == "web":
                        live_lines.append(f"- {it}")
                    else:
                        live_lines.append(f"- [중고나라 실매물] {it}")
            except Exception:
                pass

    return "\n".join(live_lines), ""

def optimize_image_pair(uploaded_file, total_count=1):
    """최종 판독용 고화질 압축본과 키워드 추출용 초경량 썸네일을 한 번에 생성합니다."""
    max_size = 760 if total_count == 1 else 520
    quality = 78 if total_count == 1 else 70

    img = Image.open(uploaded_file)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    full_img = img.copy()
    full_img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    buf_full = io.BytesIO()
    full_img.save(buf_full, format="JPEG", quality=quality, optimize=True)
    buf_full.seek(0)

    tiny_img = img.copy()
    tiny_img.thumbnail((340, 340), Image.Resampling.BILINEAR)
    buf_tiny = io.BytesIO()
    tiny_img.save(buf_tiny, format="JPEG", quality=60)
    buf_tiny.seek(0)

    return Image.open(buf_full), Image.open(buf_tiny)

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
naver_id, naver_secret = get_naver_credentials()

if not api_keys:
    st.error("⚠️ Streamlit Secrets에 'GEMINI_API_KEYS' 또는 'GEMINI_API_KEY'가 설정되지 않았습니다.")
    st.stop()

st.title("🔍 AI 종합 중고매물 감정평가사")

if not naver_id or not naver_secret:
    st.warning("⚠️ Streamlit Secrets에 `NAVER_CLIENT_ID`와 `NAVER_CLIENT_SECRET`을 등록하시면 다나와 신품 최저가 및 중고나라 실거래 시세가 실시간 연동됩니다.")

guide_hist = st.session_state.market_guide_history
latest_guide = guide_hist[0] if guide_hist else None

top_col1, top_col2, top_col3 = st.columns([2.2, 1.3, 1.1])
with top_col1:
    naver_badge = "🟢 네이버 API HUB 연동됨" if (naver_id and naver_secret) else "⚪ 네이버 키 미등록"
    updated_label = latest_guide["updated_at"] if latest_guide else "미수집"
    st.markdown(f"**무료 키 {len(api_keys)}개 | {naver_badge} | 📅 시세 기준: `{updated_label}` (누적 {len(guide_hist)}건)**")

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
    with st.spinner("다나와 신품 최저가와 중고나라 실거래 시세를 병렬 수집 중입니다... (약 2~3초)"):
        _, success = ensure_market_guide(api_keys, naver_id, naver_secret, st.session_state.refresh_days, force_refresh=True)
        if success:
            st.toast("✅ 네이버 API HUB 실측 시세 기준표가 누적 저장되었습니다!")
            st.rerun()
        else:
            err_detail = st.session_state.market_guide_error
            st.error(f"⚠️ 시세 수집 실패: {err_detail}")

expander_title = (
    f"📈 누적 시세 기준표 히스토리 보기 (총 {len(guide_hist)}건 저장됨 | 최신: {latest_guide['updated_at']})"
    if guide_hist
    else "📈 누적 시세 기준표 히스토리 보기 (선택 사항 — 필요 시 우측 '지금 시세 갱신' 클릭)"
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
        st.info("기준표가 없어도 매물 판독 시 해당 매물의 다나와·중고나라 실거래가를 즉시 조회해 정확하게 감정합니다.")
        if st.session_state.market_guide_error:
            st.caption(f"최근 상태 메시지: {st.session_state.market_guide_error}")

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
        btn_label = "⏳ 고속 시세 대조 판독 중..." if st.session_state.is_analyzing else "🚀 AI 시세 판독 시작"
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
                t_start = time.time()
                error_detail_outside = ""
                with st.status("⚡ 고속 실거래 시세 판독 진행 중...", expanded=True) as status_box:
                    try:
                        latest_saved = st.session_state.market_guide_history[0] if st.session_state.market_guide_history else None
                        guide_text = latest_saved.get("content", "") if latest_saved else ""
                        guide_date = latest_saved.get("updated_at", "미수집") if latest_saved else "실시간 핀셋 조회 모드"

                        st.write("1️⃣ 이미지 최적화 및 경량 썸네일 변환 중...")
                        compressed_imgs = []
                        tiny_imgs = []
                        if uploaded_files:
                            total_imgs = len(uploaded_files)
                            for file in uploaded_files:
                                f_img, t_img = optimize_image_pair(file, total_count=total_imgs)
                                compressed_imgs.append(f_img)
                                tiny_imgs.append(t_img)

                        st.write("2️⃣ 매물 핵심 모델 추출 및 다나와·중고나라 병렬 동시 조회 중...")
                        live_naver_data, naver_step_err = pinpoint_naver_live_check(
                            api_keys, naver_id, naver_secret, st.session_state.seller_input, tiny_imgs
                        )
                        if naver_step_err:
                            raise Exception(f"1단계 모델 식별 실패: {naver_step_err}")

                        st.write("3️⃣ 실측 데이터 기반 정밀 감정 보고서 작성 중...")
                        purpose_text = st.session_state.purpose_input.strip() or "일반적인 실사용 및 가성비 기준"
                        
                        base_prompt = f"""
                        너는 다나와 신품 최저가와 중고나라·번개장터·당근마켓 실거래 호가를 1원 단위까지 정확히 대조해 평가하는 현실적이고 공정한 중고 물품 감정평가사야.
                        사용자의 구매 목적: [{purpose_text}]
                        
                        [1. 기존 시세 기준표 (수집일시: {guide_date})]
                        {guide_text if guide_text else "없음 (아래 실시간 조회 데이터 기준)"}

                        [2. 이 매물의 핵심 부품/모델 다나와 신품가 & 중고나라 실매물 실시간 조회 결과]
                        {live_naver_data if live_naver_data else "추가 핀셋 조회 데이터 없음"}

                        [매우 중요한 시세 산정 원칙 - 환각 금지 및 현실적 실거래가 반영]
                        - 절대 2024년 옛날 부품 가격 기억(예: DDR5/DDR4 16GB가 4~5만 원이라는 식의 낡은 기억)을 사용하지 마! 반드시 위 [네이버 실측 데이터]의 실제 신품 최저가 숫자를 기준으로 계산할 것!
                        - 업자 매입가가 아닌 **개인 간 실제 거래 성사가(중고나라·번개장터·당근마켓 실거래 평균 ±5~7% 직거래 여유)**를 '적정 중고가'로 산정할 것.
                        - 조립PC 완본체의 경우 부품별 실거래 가치 외에 케이스·쿨러·파워·조립 완성도 가치를 현실적으로 반영할 것.
                        - 제시가가 적정 실거래가 범위 안에 들어오면 '적정 시세(구매 추천)', 적정가보다 저렴하면 '꿀매물', 적정가 상단보다 10% 이상 높을 때만 '다소 비쌈(네고 권장)'으로 공정하게 판정할 것.
                        
                        [다중 이미지 판독 규칙]
                        - 사용자가 여러 장의 이미지를 올렸을 때, 판매자 닉네임·가격·제품이 서로 다른 '별개의 매물들'이라면 절대 1개만 분석하고 나머지를 생략하지 마!
                        - 반드시 올라온 **모든 매물(1번 매물, 2번 매물, 3번 매물...)** 각각에 대해 아래 양식대로 개별 감정 보고서를 전부 작성해 줘.
                        - 반대로 여러 장이 '동일한 1개 매물의 상세 사진들'일 경우에만 1개의 통합 보고서로 작성해 줘.
                        """
                        
                        if category == "PC / 조립컴퓨터 / 노트북":
                            base_prompt += """
                            [PC 특수 규칙]
                            - 위 네이버 실측 데이터의 CPU·GPU·RAM(현재 16GB 1장당 신품 14만~35만 원대 시세 반영) 가격을 근거로 적정 중고가를 산정할 것.
                            - 개발/다중 작업용 32GB 램 충족 여부, CPU·SSD·파워 구성을 객관적으로 평가할 것.
                            """
                            
                        format_prompt = """
                        [출력 양식 (서로 다른 매물이 여러 개면 매물마다 구분선 --- 을 넣고 아래 양식을 반복 출력할 것)]
                        ### 🏷️ [매물 번호/판매자명] 제품 식별 및 스펙 요약
                        - (모델명 / 핵심 스펙 / 상태 특이사항 / 실측 신품가 및 부품별 실거래 가치)
                        
                        ### 💰 실거래 시세 평가
                        - **판매자 제시가:** OOO 원
                        - **실제 시장 적정 중고가:** OOO 원 ~ OOO 원 (다나와 실측 신품가 및 중고 실거래 기준)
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
                        raw_text, err_msg = call_gemini_with_rotation(api_keys, content_to_send, max_output_tokens=2200)
                        
                        if not raw_text:
                            raise Exception(f"등록된 {len(api_keys)}개의 API 키를 모두 시도했으나 실패했습니다. ({err_msg})")
                        
                        if raw_text and raw_text.strip():
                            report_text, summary_list = extract_summary_list(raw_text)
                            elapsed_sec = round(time.time() - t_start, 1)
                            
                            now_str = datetime.now().strftime("%m/%d %H:%M")
                            if summary_list:
                                split_sections = re.split(r'\n---+\n', report_text.strip())
                                for idx, s_item in enumerate(reversed(summary_list)):
                                    orig_idx = len(summary_list) - 1 - idx
                                    sec_report = split_sections[orig_idx] if len(split_sections) == len(summary_list) else report_text
                                    st.session_state.appraisal_history.insert(0, {
                                        "time": f"{now_str} ({elapsed_sec}초)",
                                        "category": category,
                                        "title": s_item.get("item_name", f"매물 {orig_idx+1}"),
                                        "report": sec_report,
                                        "summary": s_item
                                    })
                            else:
                                fallback_title = st.session_state.seller_input.strip().splitlines()[0][:35] if st.session_state.seller_input.strip() else (uploaded_files[0].name if uploaded_files else "매물")
                                st.session_state.appraisal_history.insert(0, {
                                    "time": f"{now_str} ({elapsed_sec}초)",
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
                            status_box.update(label=f"✅ 판독 완료! (총 {elapsed_sec}초 소요)", state="complete")
                            sync_to_local_storage()
                            st.session_state.is_analyzing = False
                            st.rerun()
                        else:
                            st.session_state.is_analyzing = False
                            status_box.update(label="⚠️ 응답 비어 있음", state="error")
                            error_detail_outside = "AI 응답이 비어 있습니다. 다시 한 번 판독 시작을 눌러주세요."
                            
                    except Exception as e:
                        st.session_state.is_analyzing = False
                        status_box.update(label="❌ 판독 오류", state="error")
                        error_detail_outside = str(e)

                if error_detail_outside:
                    st.error(f"판독 중 오류가 발생했습니다: {error_detail_outside}")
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
