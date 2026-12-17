"""
CICERO — Civic Record Pipeline & Vector Archive
Minimalist Italian modern / Zara-editorial Streamlit interface with live pipeline & VRAM debugging console.
"""

from datetime import datetime
import html
import os
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

st.set_page_config(
    page_title="CICERO — Civic Vector Pipeline",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "ui_logs" not in st.session_state:
    st.session_state["ui_logs"] = []
if "pipeline_stage" not in st.session_state:
    st.session_state["pipeline_stage"] = "retrieve"
if "last_results" not in st.session_state:
    st.session_state["last_results"] = None


# ---------------------------------------------------------------------------
# Helpers: Telemetry, Logging & Local Direct-Read Fallback
# ---------------------------------------------------------------------------
def log_ui_action(message: str, level: str = "UI") -> None:
    """Append a timestamped event to the frontend diagnostic ring buffer."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    st.session_state["ui_logs"].append(f"{stamp} [{level}] {message}")
    if len(st.session_state["ui_logs"]) > 300:
        st.session_state["ui_logs"] = st.session_state["ui_logs"][-300:]


def format_timestamp(seconds: float | int | None) -> str:
    """Format seconds as MM:SS or HH:MM:SS."""
    total = max(0, int(float(seconds or 0)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def build_timestamped_url(base_url: str, start_time: float) -> str:
    """Append `t=<seconds>s` cleanly to a YouTube URL."""
    if not base_url:
        return ""
    seconds = max(0, int(start_time))
    parsed = urlparse(base_url)
    query_params = parse_qs(parsed.query)
    query_params["t"] = [f"{seconds}s"]
    return urlunparse(parsed._replace(query=urlencode(query_params, doseq=True)))


def fetch_system_telemetry(api_url: str) -> dict[str, Any]:
    """Fetch live telemetry from FastAPI `/stats`, falling back cleanly to local DB inspection."""
    try:
        resp = requests.get(f"{api_url}/stats", timeout=2.0)
        if resp.status_code == 200:
            data = resp.json()
            data["api_online"] = True
            return data
    except requests.RequestException:
        pass

    # Fallback: FastAPI may be an older running instance with only `/health`, or offline.
    try:
        resp_h = requests.get(f"{api_url}/health", timeout=1.5)
        if resp_h.status_code == 200:
            h_data = resp_h.json()
            from db import get_archive_stats

            return {
                "api_online": True,
                "device": h_data.get("device", "local"),
                **get_archive_stats(),
            }
    except Exception:
        pass

    try:
        from unpack_db import ensure_database_unpacked
        from db import get_archive_stats, init_databases

        ensure_database_unpacked()
        init_databases()
        return {
            "api_online": False,
            "device": "local-direct",
            **get_archive_stats(),
        }
    except Exception:
        return {
            "api_online": False,
            "device": "offline",
            "transcripts_vectors": 0,
            "meetings_vectors": 0,
            "laws_vectors": 0,
            "total_vectors": 0,
            "videos_count": 0,
            "statute_chapters": 0,
            "statute_sections": 0,
        }


def fetch_indexed_videos(api_url: str, api_online: bool) -> list[dict[str, Any]]:
    """Fetch ingested proceedings via FastAPI or direct SQLite fallback."""
    if api_online:
        try:
            resp = requests.get(f"{api_url}/videos", timeout=3.0)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException:
            pass
    try:
        from db import list_all_videos

        return list_all_videos()
    except Exception:
        return []


def fetch_backend_logs(api_url: str, api_online: bool) -> list[str]:
    """Fetch backend pipeline & VRAM ring-buffer logs when FastAPI is reachable."""
    if not api_online:
        return ["[BACKEND] FastAPI server offline (start `uvicorn main:app --port 8000` for GPU ingestion & VRAM logs)."]
    try:
        resp = requests.get(f"{api_url}/logs", timeout=2.5)
        resp.raise_for_status()
        return resp.json().get("logs", [])
    except requests.RequestException as exc:
        return [f"[BACKEND] Log endpoint unreachable: {exc}"]


def local_direct_keyword_search(
    query: str,
    collection_key: str,
    top_k: int,
    speaker_filter: str | None,
) -> dict[str, Any]:
    """Direct local ChromaDB phrase search fallback when FastAPI server is not running."""
    from db import (
        get_laws_collection,
        get_meetings_collection,
        get_transcripts_collection,
        get_videos_by_ids,
    )

    col_builders = {
        "transcripts": get_transcripts_collection,
        "meetings": get_meetings_collection,
        "laws": get_laws_collection,
    }
    keys = ["transcripts", "meetings", "laws"] if collection_key == "all" else [collection_key]
    needle = query.strip().lower()
    speaker_needle = (speaker_filter or "").strip().lower()
    results: list[dict[str, Any]] = []

    for k in keys:
        if k == "laws" and speaker_needle:
            continue
        try:
            col = col_builders[k]()
            total = col.count()
        except Exception:
            continue

        matched_docs: list[str] = []
        matched_metas: list[dict[str, Any]] = []
        for offset in range(0, total, 2500):
            batch = col.get(limit=2500, offset=offset, include=["documents", "metadatas"])
            for doc, meta in zip(batch.get("documents", []), batch.get("metadatas", [])):
                if doc and needle in doc.lower():
                    matched_docs.append(doc)
                    matched_metas.append(meta or {})

        if k == "transcripts":
            vids = list({m.get("video_id", "") for m in matched_metas if m.get("video_id")})
            vmap = get_videos_by_ids(vids)
            for doc, meta in zip(matched_docs, matched_metas):
                sp = meta.get("speakers", "")
                if speaker_needle and speaker_needle not in sp.lower():
                    continue
                vid = meta.get("video_id", "")
                st_s = float(meta.get("start_time", 0.0))
                en_s = float(meta.get("end_time", st_s))
                vinfo = vmap.get(vid, {})
                b_url = vinfo.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
                results.append(
                    {
                        "collection": "transcripts",
                        "reference": vid,
                        "video_id": vid,
                        "title": vinfo.get("title") or meta.get("title") or f"Proceeding ({vid})",
                        "url": b_url,
                        "timestamped_url": build_timestamped_url(b_url, st_s),
                        "channel": vinfo.get("channel") or meta.get("channel", ""),
                        "upload_date": vinfo.get("upload_date") or meta.get("upload_date", ""),
                        "start_time": st_s,
                        "end_time": en_s,
                        "speakers": sp,
                        "score": 1.0,
                        "text": doc,
                    }
                )
        elif k == "meetings":
            for doc, meta in zip(matched_docs, matched_metas):
                v_spk = str(meta.get("verified_speaker") or "")
                if speaker_needle and speaker_needle not in v_spk.lower():
                    continue
                fname = meta.get("file_name", "Document")
                ftype = str(meta.get("file_type", "")).upper()
                d_url = str(meta.get("direct_url") or "")
                click_url = d_url if d_url.startswith("http") else ""
                results.append(
                    {
                        "collection": "meetings",
                        "reference": f"{fname} ({ftype})" if ftype else fname,
                        "title": meta.get("meeting_title") or meta.get("folder_name") or "Agenda Packet",
                        "url": click_url,
                        "timestamped_url": click_url,
                        "upload_date": meta.get("meeting_date", ""),
                        "channel": ftype or "DOCUMENT",
                        "speakers": v_spk,
                        "score": 1.0,
                        "text": doc,
                    }
                )
        elif k == "laws":
            for doc, meta in zip(matched_docs, matched_metas):
                sec = meta.get("section", "")
                chap = meta.get("chapter", "")
                cat = meta.get("category", "Florida Statutes")
                catchline = meta.get("catchline", "")
                results.append(
                    {
                        "collection": "laws",
                        "reference": f"Chapter {chap} · {cat}" if chap else cat,
                        "title": f"Fla. Stat. § {sec} — {catchline}" if catchline else f"Fla. Stat. § {sec}",
                        "upload_date": "",
                        "channel": cat,
                        "score": 1.0,
                        "text": doc,
                    }
                )

    total_matches = len(results)
    return {
        "query": query,
        "collection": collection_key,
        "mode": "keyword",
        "total_matches": total_matches,
        "results": results[: max(top_k, 50)],
    }


def highlight_excerpt(raw_text: str, query: str, is_keyword_mode: bool) -> str:
    """HTML-escape excerpt text and subtly underline exact matches in phrase mode."""
    escaped = html.escape(raw_text.strip())
    if is_keyword_mode and query.strip():
        pattern = re.compile(re.escape(html.escape(query.strip())), re.IGNORECASE)
        escaped = pattern.sub(
            lambda m: f'<mark class="cicero-mark">{m.group(0)}</mark>',
            escaped,
        )
    return escaped


# ---------------------------------------------------------------------------
# Italian Modern / Zara Editorial Styling
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Bodoni+Moda:ital,opsz,wght@0,6..96,400;0,6..96,500;1,6..96,400&family=JetBrains+Mono:wght@400;500&family=Plus+Jakarta+Sans:wght@300;400;500;600&display=swap');

    :root {
        --bg-alabaster: #FAF9F6;
        --bg-stone: #F2EFE9;
        --bg-white: #FFFFFF;
        --ink-obsidian: #111110;
        --ink-graphite: #57534E;
        --ink-taupe: #8A847A;
        --line-hair: #E2DDD4;
        --line-strong: #111110;
        --accent-siena: #8C4A2F;
        --console-bg: #111110;
        --console-ink: #E7E3DC;
    }

    /* Base Canvas & Typography */
    .stApp {
        background-color: var(--bg-alabaster) !important;
        color: var(--ink-obsidian) !important;
        font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif !important;
    }

    .block-container {
        padding-top: 2.1rem !important;
        padding-bottom: 3rem !important;
        max-width: 1380px !important;
    }

    /* Hide default Streamlit chrome clutter */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header[data-testid="stHeader"] {
        background: transparent !important;
    }

    /* Left Architectural Rail (Sidebar) */
    [data-testid="stSidebar"] {
        background-color: var(--bg-stone) !important;
        border-right: 1px solid var(--line-hair) !important;
    }
    [data-testid="stSidebar"] .block-container {
        padding-top: 1.8rem !important;
    }

    /* Sharp Zara-style Rectilinear Inputs & Selects */
    .stTextInput input,
    .stNumberInput input,
    [data-baseweb="select"] > div,
    [data-baseweb="base-input"] {
        border-radius: 0px !important;
        background-color: var(--bg-white) !important;
        border-color: var(--line-hair) !important;
        color: var(--ink-obsidian) !important;
        font-family: 'Plus Jakarta Sans', sans-serif !important;
        font-size: 0.86rem !important;
        box-shadow: none !important;
    }
    .stTextInput input:focus,
    .stNumberInput input:focus,
    [data-baseweb="select"] > div:focus-within {
        border-color: var(--ink-obsidian) !important;
        box-shadow: none !important;
    }

    /* Micro-tracked Uppercase Widget Labels */
    .stTextInput label p,
    .stNumberInput label p,
    .stSelectbox label p,
    .stSlider label p {
        font-family: 'Plus Jakarta Sans', sans-serif !important;
        font-size: 0.66rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.18em !important;
        text-transform: uppercase !important;
        color: var(--ink-graphite) !important;
    }

    /* Zara Editorial Buttons: Solid Obsidian Primary & Hairline Secondary */
    .stButton > button,
    .stFormSubmitButton > button,
    .stLinkButton > a {
        border-radius: 0px !important;
        font-family: 'Plus Jakarta Sans', sans-serif !important;
        font-size: 0.70rem !important;
        font-weight: 500 !important;
        letter-spacing: 0.19em !important;
        text-transform: uppercase !important;
        padding: 0.58rem 1.1rem !important;
        transition: all 0.16s ease !important;
        box-shadow: none !important;
    }
    .stButton > button[kind="primary"],
    .stFormSubmitButton > button[kind="primary"] {
        background-color: var(--ink-obsidian) !important;
        color: var(--bg-alabaster) !important;
        border: 1px solid var(--ink-obsidian) !important;
    }
    .stButton > button[kind="primary"]:hover,
    .stFormSubmitButton > button[kind="primary"]:hover {
        background-color: #2B2927 !important;
        border-color: #2B2927 !important;
    }
    .stButton > button[kind="secondary"],
    .stFormSubmitButton > button[kind="secondary"],
    .stLinkButton > a {
        background-color: var(--bg-white) !important;
        color: var(--ink-obsidian) !important;
        border: 1px solid var(--line-hair) !important;
    }
    .stButton > button[kind="secondary"]:hover,
    .stLinkButton > a:hover {
        border-color: var(--ink-obsidian) !important;
        background-color: var(--ink-obsidian) !important;
        color: var(--bg-alabaster) !important;
    }

    /* Form Container — Clean Architectural Hairline Frame */
    [data-testid="stForm"] {
        background-color: var(--bg-white) !important;
        border: 1px solid var(--line-hair) !important;
        border-radius: 0px !important;
        padding: 1.35rem 1.5rem 1.45rem 1.5rem !important;
        box-shadow: none !important;
    }

    /* Masthead */
    .cicero-masthead {
        display: flex;
        justify-content: space-between;
        align-items: flex-end;
        padding-bottom: 1.15rem;
        border-bottom: 1px solid var(--ink-obsidian);
        margin-bottom: 1.25rem;
        gap: 1.5rem;
        flex-wrap: wrap;
    }
    .cicero-brand-kicker {
        font-size: 0.64rem;
        font-weight: 500;
        letter-spacing: 0.24em;
        text-transform: uppercase;
        color: var(--ink-taupe);
        margin-bottom: 0.25rem;
    }
    .cicero-wordmark {
        font-family: 'Bodoni Moda', Georgia, serif;
        font-size: 2.65rem;
        font-weight: 400;
        letter-spacing: 0.16em;
        line-height: 1.0;
        color: var(--ink-obsidian);
        margin: 0;
    }
    .cicero-telemetry {
        display: flex;
        gap: 1.65rem;
        align-items: flex-end;
        flex-wrap: wrap;
    }
    .cicero-stat {
        text-align: right;
    }
    .cicero-stat-val {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.92rem;
        font-weight: 500;
        color: var(--ink-obsidian);
        letter-spacing: 0.03em;
    }
    .cicero-stat-lbl {
        font-size: 0.60rem;
        letter-spacing: 0.20em;
        text-transform: uppercase;
        color: var(--ink-taupe);
        margin-top: 0.15rem;
    }
    .status-dot-online {
        display: inline-block;
        width: 6px;
        height: 6px;
        background-color: #2D6A4F;
        margin-right: 6px;
        vertical-align: middle;
    }
    .status-dot-local {
        display: inline-block;
        width: 6px;
        height: 6px;
        background-color: var(--accent-siena);
        margin-right: 6px;
        vertical-align: middle;
    }

    /* 5-Stage Linear Minimalist Pipeline Strip */
    .pipeline-grid {
        display: grid;
        grid-template-columns: repeat(5, 1fr);
        border: 1px solid var(--line-hair);
        background-color: var(--bg-white);
        margin-bottom: 2.0rem;
    }
    .pipeline-node {
        padding: 0.78rem 1.0rem;
        border-right: 1px solid var(--line-hair);
        border-top: 2px solid transparent;
    }
    .pipeline-node:last-child {
        border-right: none;
    }
    .pipeline-node.active {
        border-top: 2px solid var(--ink-obsidian);
        background-color: #FDFCFA;
    }
    .pipeline-idx {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.63rem;
        color: var(--ink-taupe);
        letter-spacing: 0.12em;
    }
    .pipeline-name {
        font-size: 0.71rem;
        font-weight: 600;
        letter-spacing: 0.17em;
        text-transform: uppercase;
        color: var(--ink-obsidian);
        margin-top: 0.18rem;
    }
    .pipeline-spec {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.64rem;
        color: var(--ink-graphite);
        margin-top: 0.18rem;
    }

    /* Section Headers */
    .section-eyebrow {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        border-bottom: 1px solid var(--line-hair);
        padding-bottom: 0.45rem;
        margin-bottom: 0.95rem;
    }
    .section-eyebrow-title {
        font-size: 0.70rem;
        font-weight: 600;
        letter-spacing: 0.22em;
        text-transform: uppercase;
        color: var(--ink-obsidian);
    }
    .section-eyebrow-meta {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.65rem;
        color: var(--ink-taupe);
        letter-spacing: 0.08em;
    }

    /* Sidebar Archive Rows */
    .archive-row {
        padding: 0.52rem 0;
        border-bottom: 1px solid #E5E0D6;
        font-size: 0.77rem;
        line-height: 1.35;
    }
    .archive-row a {
        color: var(--ink-obsidian) !important;
        text-decoration: none !important;
        font-weight: 500;
    }
    .archive-row a:hover {
        text-decoration: underline !important;
    }
    .archive-meta {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.64rem;
        color: var(--ink-taupe);
        margin-top: 0.15rem;
    }

    /* Editorial Search Result Cards */
    .result-card {
        background-color: var(--bg-white);
        border: 1px solid var(--line-hair);
        border-left: 2px solid var(--ink-obsidian);
        padding: 1.15rem 1.35rem;
        margin-bottom: 0.85rem;
    }
    .result-top {
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        gap: 1rem;
        margin-bottom: 0.55rem;
    }
    .result-badge-bar {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.65rem;
        letter-spacing: 0.10em;
        text-transform: uppercase;
        color: var(--ink-taupe);
        margin-bottom: 0.25rem;
    }
    .result-tag {
        color: var(--ink-obsidian);
        font-weight: 500;
    }
    .result-title {
        font-family: 'Bodoni Moda', Georgia, serif;
        font-size: 1.14rem;
        font-weight: 500;
        color: var(--ink-obsidian);
        letter-spacing: 0.01em;
        line-height: 1.25;
    }
    .result-watch-link {
        display: inline-block;
        white-space: nowrap;
        border: 1px solid var(--ink-obsidian);
        color: var(--ink-obsidian) !important;
        background-color: var(--bg-white);
        text-decoration: none !important;
        font-size: 0.64rem;
        font-weight: 600;
        letter-spacing: 0.17em;
        text-transform: uppercase;
        padding: 0.42rem 0.78rem;
        transition: all 0.15s ease;
    }
    .result-watch-link:hover {
        background-color: var(--ink-obsidian);
        color: var(--bg-alabaster) !important;
    }
    .result-excerpt {
        font-size: 0.87rem;
        line-height: 1.65;
        color: #262523;
        border-top: 1px solid #F0ECE4;
        padding-top: 0.68rem;
        margin-top: 0.45rem;
        white-space: pre-wrap;
    }
    mark.cicero-mark {
        background-color: #EFE8DA;
        color: var(--ink-obsidian);
        padding: 0 2px;
        border-bottom: 1px solid var(--ink-obsidian);
    }

    /* Architectural Obsidian Debugging Console */
    .console-header-bar {
        background-color: var(--console-bg);
        color: var(--console-ink);
        padding: 0.58rem 1.0rem;
        display: flex;
        justify-content: space-between;
        align-items: center;
        border: 1px solid var(--ink-obsidian);
        border-bottom: 1px solid #2A2927;
        margin-top: 0.35rem;
    }
    .console-title {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.66rem;
        letter-spacing: 0.16em;
        text-transform: uppercase;
        color: #EAE6DF;
    }
    .console-meta {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.63rem;
        color: #8E8980;
    }
    .console-pre {
        background-color: var(--console-bg);
        color: var(--console-ink);
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.73rem;
        line-height: 1.55;
        padding: 0.95rem 1.05rem;
        margin: 0;
        border: 1px solid var(--ink-obsidian);
        border-top: none;
        max-height: 300px;
        overflow-y: auto;
        white-space: pre-wrap;
        word-break: break-word;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Sidebar: 01 / Ingestion Pipeline & 02 / Proceedings Index
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown(
        """
        <div class="section-eyebrow">
            <span class="section-eyebrow-title">01 / Ingest Stream</span>
            <span class="section-eyebrow-meta">VRAM-SEQUENTIAL</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("Endpoint Configuration", expanded=False):
        api_url = st.text_input("FastAPI Base URL", value=API_BASE_URL).rstrip("/")

    telemetry = fetch_system_telemetry(api_url)
    api_online = bool(telemetry.get("api_online", False))

    youtube_url = st.text_input(
        "Source YouTube URL",
        placeholder="https://www.youtube.com/watch?v=...",
    )
    diarization_choice = st.selectbox(
        "Diarization Stage",
        options=["WavLM Local GPU", "Bypass (Single Speaker)"],
        index=0,
        help="Runs microsoft/wavlm-base-plus-sv sequentially in VRAM with automatic CUDA cache purge.",
    )
    diarization_mode = "wavlm_local" if diarization_choice.startswith("WavLM") else "off"
    process_btn = st.button("Execute Pipeline", type="primary", use_container_width=True)

    if process_btn:
        if not youtube_url.strip():
            log_ui_action("Ingestion aborted: empty source URL.", level="WARN")
            st.warning("Provide a YouTube URL to execute the ingestion pipeline.")
        elif not api_online:
            log_ui_action(
                f"Ingestion blocked: FastAPI backend offline at {api_url}.",
                level="ERROR",
            )
            st.error("Start the FastAPI engine (`uvicorn main:app --port 8000`) to run GPU ingestion.")
        else:
            st.session_state["pipeline_stage"] = "ingest"
            t0 = time.perf_counter()
            log_ui_action(
                f"Pipeline started -> url='{youtube_url.strip()}' diarization={diarization_mode}"
            )
            with st.spinner("Executing pipeline: Acquire -> Whisper -> WavLM -> BGE-768 -> ChromaDB"):
                try:
                    response = requests.post(
                        f"{api_url}/ingest",
                        json={"url": youtube_url.strip(), "diarization_mode": diarization_mode},
                        timeout=900,
                    )
                    elapsed = time.perf_counter() - t0
                    if response.status_code == 200:
                        data = response.json()
                        speakers_str = ", ".join(data.get("speakers_detected", [])) or "N/A"
                        log_ui_action(
                            f"Pipeline complete ({elapsed:.1f}s): '{data['title']}' | "
                            f"chunks={data['chunks_count']} segments={data['segments_count']} speakers=[{speakers_str}]"
                        )
                        st.success(
                            f"Indexed {data['title']} — {data['chunks_count']} vectors ({elapsed:.1f}s)"
                        )
                        telemetry = fetch_system_telemetry(api_url)
                    else:
                        detail = response.json().get("detail", response.text)
                        log_ui_action(
                            f"Pipeline error HTTP {response.status_code} ({elapsed:.1f}s): {detail}",
                            level="ERROR",
                        )
                        st.error(f"Pipeline error: {detail}")
                except requests.RequestException as exc:
                    log_ui_action(f"Ingestion transport exception: {exc}", level="ERROR")
                    st.error(f"FastAPI connection error: {exc}")
                finally:
                    st.session_state["pipeline_stage"] = "retrieve"

    st.markdown("<div style='height: 1.35rem;'></div>", unsafe_allow_html=True)

    videos = fetch_indexed_videos(api_url, api_online)
    st.markdown(
        f"""
        <div class="section-eyebrow">
            <span class="section-eyebrow-title">02 / Proceedings</span>
            <span class="section-eyebrow-meta">{len(videos)} INDEXED</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    archive_filter = st.text_input(
        "Filter Index",
        placeholder="Date or title...",
        label_visibility="collapsed",
    )

    filtered_videos = videos
    if archive_filter.strip():
        q_low = archive_filter.strip().lower()
        filtered_videos = [
            v
            for v in videos
            if q_low in str(v.get("title", "")).lower()
            or q_low in str(v.get("upload_date", "")).lower()
        ]

    if not filtered_videos:
        st.caption("No matching proceedings in index.")
    else:
        with st.container(height=360, border=False):
            rows_html = []
            for vid in filtered_videos:
                v_title = html.escape(str(vid.get("title", "Untitled Proceeding")))
                v_url = html.escape(str(vid.get("url", "#")))
                meta_tokens = []
                if vid.get("upload_date"):
                    meta_tokens.append(html.escape(str(vid["upload_date"])))
                if vid.get("duration"):
                    meta_tokens.append(format_timestamp(vid["duration"]))
                meta_line = " · ".join(meta_tokens)
                rows_html.append(
                    f'<div class="archive-row">'
                    f'<a href="{v_url}" target="_blank" rel="noopener noreferrer">{v_title} ↗</a>'
                    f'<div class="archive-meta">{meta_line}</div>'
                    f"</div>"
                )
            st.markdown("".join(rows_html), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Main Canvas: Editorial Masthead & 5-Stage Linear Pipeline Strip
# ---------------------------------------------------------------------------
device_label = str(telemetry.get("device", "local")).upper()
status_dot = (
    '<span class="status-dot-online"></span>API · ' + html.escape(device_label)
    if api_online
    else '<span class="status-dot-local"></span>DIRECT · LOCAL'
)

st.markdown(
    f"""
    <div class="cicero-masthead">
        <div>
            <div class="cicero-brand-kicker">CIVIC RECORD PIPELINE &nbsp;/&nbsp; VECTOR ARCHIVE</div>
            <h1 class="cicero-wordmark">CICERO</h1>
        </div>
        <div class="cicero-telemetry">
            <div class="cicero-stat">
                <div class="cicero-stat-val">{telemetry.get("total_vectors", 0):,}</div>
                <div class="cicero-stat-lbl">Total Vectors</div>
            </div>
            <div class="cicero-stat">
                <div class="cicero-stat-val">{telemetry.get("videos_count", 0):,}</div>
                <div class="cicero-stat-lbl">Proceedings</div>
            </div>
            <div class="cicero-stat">
                <div class="cicero-stat-val">{telemetry.get("meetings_vectors", 0):,}</div>
                <div class="cicero-stat-lbl">Doc Chunks</div>
            </div>
            <div class="cicero-stat">
                <div class="cicero-stat-val">{telemetry.get("statute_sections", 0):,}</div>
                <div class="cicero-stat-lbl">FL Statutes</div>
            </div>
            <div class="cicero-stat">
                <div class="cicero-stat-val">{status_dot}</div>
                <div class="cicero-stat-lbl">Engine Node</div>
            </div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

active_ingest = "active" if st.session_state["pipeline_stage"] == "ingest" else ""
active_retrieve = "active" if st.session_state["pipeline_stage"] == "retrieve" else ""

st.markdown(
    f"""
    <div class="pipeline-grid">
        <div class="pipeline-node {active_ingest}">
            <div class="pipeline-idx">STAGE 01</div>
            <div class="pipeline-name">Acquire</div>
            <div class="pipeline-spec">yt-dlp · 16kHz PCM</div>
        </div>
        <div class="pipeline-node {active_ingest}">
            <div class="pipeline-idx">STAGE 02</div>
            <div class="pipeline-name">Transcribe</div>
            <div class="pipeline-spec">Faster-Whisper · VAD</div>
        </div>
        <div class="pipeline-node {active_ingest}">
            <div class="pipeline-idx">STAGE 03</div>
            <div class="pipeline-name">Diarize</div>
            <div class="pipeline-spec">WavLM-SV · VRAM Purge</div>
        </div>
        <div class="pipeline-node {active_ingest}">
            <div class="pipeline-idx">STAGE 04</div>
            <div class="pipeline-name">Vectorize</div>
            <div class="pipeline-spec">BGE-Base · 768-Dim</div>
        </div>
        <div class="pipeline-node {active_retrieve}">
            <div class="pipeline-idx">STAGE 05</div>
            <div class="pipeline-name">Retrieve</div>
            <div class="pipeline-spec">ChromaDB · Cosine / Scan</div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Stage 03 / Vector Archive Inquiry
# ---------------------------------------------------------------------------
st.markdown(
    """
    <div class="section-eyebrow">
        <span class="section-eyebrow-title">03 / Vector Archive Inquiry</span>
        <span class="section-eyebrow-meta">SEMANTIC BGE-768 &amp; EXHAUSTIVE PHRASE RETRIEVAL</span>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.form("search_form", clear_on_submit=False):
    query = st.text_input(
        "Query Statement or Exact Phrase",
        value="fund balance reserve",
        placeholder="e.g., fund balance reserve requirement  OR  1006.07  OR  performance bonus",
    )

    c_corpus, c_mode, c_topk, c_min, c_spk, c_btn = st.columns(
        [1.7, 1.8, 0.85, 0.95, 1.25, 1.05],
        vertical_alignment="bottom",
    )
    with c_corpus:
        corpus_label = st.selectbox(
            "Corpus",
            options=[
                "All Collections",
                "Proceedings (Video)",
                "Agendas & PDFs",
                "Florida Statutes",
            ],
            index=0,
        )
    with c_mode:
        search_mode_label = st.selectbox(
            "Retrieval Method",
            options=[
                "Semantic Top-K",
                "Semantic Threshold",
                "Exact Phrase Scan",
            ],
            index=0,
        )
    with c_topk:
        top_k = st.number_input("Limit (K)", min_value=1, max_value=200, value=12)
    with c_min:
        min_score = st.number_input(
            "Min Score",
            min_value=0.25,
            max_value=0.95,
            value=0.55,
            step=0.05,
            format="%.2f",
        )
    with c_spk:
        speaker_filter = st.text_input("Speaker", placeholder="Optional")
    with c_btn:
        search_submitted = st.form_submit_button(
            "Run Query",
            type="primary",
            use_container_width=True,
        )

corpus_map = {
    "All Collections": "all",
    "Proceedings (Video)": "transcripts",
    "Agendas & PDFs": "meetings",
    "Florida Statutes": "laws",
}
mode_map = {
    "Semantic Top-K": "top_k",
    "Semantic Threshold": "semantic_all",
    "Exact Phrase Scan": "keyword",
}

if search_submitted:
    if not query.strip():
        log_ui_action("Query rejected: empty query string.", level="WARN")
        st.warning("Enter a search phrase or natural-language question.")
    else:
        selected_corpus = corpus_map[corpus_label]
        selected_mode = mode_map[search_mode_label]
        t_start = time.perf_counter()

        log_ui_action(
            f"Query dispatched -> q='{query.strip()}' corpus={selected_corpus} "
            f"mode={selected_mode} k={int(top_k)} speaker='{speaker_filter.strip() or '*'}'"
        )

        with st.spinner("Querying vector archive..."):
            if api_online:
                try:
                    resp = requests.post(
                        f"{api_url}/search",
                        json={
                            "query": query.strip(),
                            "collection": selected_corpus,
                            "mode": selected_mode,
                            "top_k": int(top_k),
                            "min_score": float(min_score),
                            "speaker": speaker_filter.strip() or None,
                        },
                        timeout=120,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                    payload["elapsed_ms"] = elapsed_ms
                    payload["engine"] = "fastapi"
                    st.session_state["last_results"] = payload
                    log_ui_action(
                        f"Query resolved via FastAPI ({elapsed_ms:.0f} ms) -> "
                        f"{payload.get('total_matches', 0)} match(es)."
                    )
                except requests.RequestException as exc:
                    log_ui_action(f"FastAPI query error: {exc}", level="ERROR")
                    st.error(f"Search request failed: {exc}")
            else:
                if selected_mode != "keyword":
                    log_ui_action(
                        "FastAPI offline -> falling back to local Exact Phrase Scan on ChromaDB.",
                        level="FALLBACK",
                    )
                payload = local_direct_keyword_search(
                    query=query.strip(),
                    collection_key=selected_corpus,
                    top_k=int(top_k),
                    speaker_filter=speaker_filter.strip() or None,
                )
                elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                payload["elapsed_ms"] = elapsed_ms
                payload["engine"] = "local-direct"
                st.session_state["last_results"] = payload
                log_ui_action(
                    f"Query resolved via local ChromaDB reader ({elapsed_ms:.0f} ms) -> "
                    f"{payload.get('total_matches', 0)} match(es)."
                )

# Auto-run initial warm-up query on startup so Retrieved Records populates immediately
if st.session_state.get("last_results") is None:
    startup_q = (query or "fund balance reserve").strip()
    t_start = time.perf_counter()
    try:
        if api_online:
            resp = requests.post(
                f"{api_url}/search",
                json={
                    "query": startup_q,
                    "collection": "all",
                    "mode": "top_k",
                    "top_k": 6,
                    "min_score": float(min_score),
                    "speaker": None,
                },
                timeout=30,
            )
            resp.raise_for_status()
            payload = resp.json()
            payload["elapsed_ms"] = (time.perf_counter() - t_start) * 1000.0
            payload["engine"] = "fastapi"
        else:
            payload = local_direct_keyword_search(
                query=startup_q,
                collection_key="all",
                top_k=6,
                speaker_filter=None,
            )
            payload["elapsed_ms"] = (time.perf_counter() - t_start) * 1000.0
            payload["engine"] = "local-direct"
        st.session_state["last_results"] = payload
        log_ui_action(
            f"Initial startup query '{startup_q}' populated {payload.get('total_matches', 0)} record(s)."
        )
    except Exception as exc:
        log_ui_action(f"Initial startup query skipped: {exc}", level="WARN")

# Render active search results cleanly across reruns
active_payload = st.session_state.get("last_results")
if active_payload is not None:
    results = active_payload.get("results", [])
    total_matches = active_payload.get("total_matches", len(results))
    elapsed_ms = active_payload.get("elapsed_ms", 0.0)
    used_mode = active_payload.get("mode", "top_k")
    used_query = active_payload.get("query", "")

    st.markdown(
        f"""
        <div class="section-eyebrow" style="margin-top: 1.15rem;">
            <span class="section-eyebrow-title">Retrieved Records ({total_matches})</span>
            <span class="section-eyebrow-meta">{elapsed_ms:.0f} MS &nbsp;·&nbsp; MODE: {html.escape(used_mode.upper())}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not results:
        st.caption("No matching vector segments returned. Adjust the threshold, switch corpus, or try Exact Phrase Scan.")
    else:
        display_cap = len(results) if used_mode == "top_k" else max(int(top_k), 50)
        visible_results = results[:display_cap]
        if len(results) > display_cap:
            st.caption(
                f"Displaying first {display_cap} of {total_matches:,} matching segments — raise Limit (K) up to 200 to expand."
            )

        col_label_map = {
            "transcripts": "PROCEEDING",
            "meetings": "AGENDA / PDF",
            "laws": "FL STATUTE",
        }
        for idx, item in enumerate(visible_results, start=1):
            col_type = item.get("collection", "transcripts")
            badge_tag = col_label_map.get(col_type, col_type.upper())

            meta_tokens = [f'<span class="result-tag">{idx:02d} / {badge_tag}</span>']
            if item.get("upload_date"):
                meta_tokens.append(html.escape(str(item["upload_date"])))

            if col_type == "transcripts":
                start_ts = format_timestamp(item.get("start_time", 0))
                end_ts = format_timestamp(item.get("end_time", item.get("start_time", 0)))
                meta_tokens.append(f"{start_ts}–{end_ts}")
                if item.get("speakers"):
                    meta_tokens.append(html.escape(str(item["speakers"])))
            else:
                if item.get("speakers"):
                    meta_tokens.append(html.escape(str(item["speakers"])))
                if item.get("reference"):
                    meta_tokens.append(html.escape(str(item["reference"])))

            score_val = float(item.get("score", 0.0))
            meta_tokens.append(f"SCORE {score_val:.3f}")

            watch_cta = ""
            if item.get("timestamped_url"):
                t_url = html.escape(str(item["timestamped_url"]))
                if col_type == "transcripts":
                    start_ts = format_timestamp(item.get("start_time", 0))
                    cta_label = f"Open {start_ts} ↗"
                else:
                    cta_label = "Open Source ↗"
                watch_cta = (
                    f'<a class="result-watch-link" href="{t_url}" '
                    f'target="_blank" rel="noopener noreferrer">{cta_label}</a>'
                )

            safe_title = html.escape(str(item.get("title", "Record")))
            formatted_excerpt = highlight_excerpt(
                str(item.get("text", "")),
                used_query,
                is_keyword_mode=(used_mode == "keyword"),
            )

            st.markdown(
                f"""
                <div class="result-card">
                    <div class="result-top">
                        <div>
                            <div class="result-badge-bar">{' &nbsp;·&nbsp; '.join(meta_tokens)}</div>
                            <div class="result-title">{safe_title}</div>
                        </div>
                        {watch_cta}
                    </div>
                    <div class="result-excerpt">{formatted_excerpt}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# ---------------------------------------------------------------------------
# Stage 04 / Debugging Console (Frontend Events + Backend Pipeline & VRAM Logs)
# ---------------------------------------------------------------------------
st.markdown("<div style='height: 1.75rem;'></div>", unsafe_allow_html=True)
st.markdown(
    """
    <div class="section-eyebrow">
        <span class="section-eyebrow-title">04 / Diagnostic &amp; VRAM Console</span>
        <span class="section-eyebrow-meta">LIVE TELEMETRY STREAM</span>
    </div>
    """,
    unsafe_allow_html=True,
)

ctrl_1, ctrl_2, ctrl_3, _ = st.columns([1.05, 1.15, 1.15, 4.65], vertical_alignment="bottom")
with ctrl_1:
    if st.button("Refresh Stream", use_container_width=True):
        log_ui_action("Manual console stream refresh triggered.")
with ctrl_2:
    if st.button("Clear UI Buffer", use_container_width=True):
        st.session_state["ui_logs"] = []
with ctrl_3:
    tail_limit = st.selectbox(
        "Buffer Tail",
        options=[60, 120, 250],
        index=1,
        label_visibility="collapsed",
    )

backend_logs = fetch_backend_logs(api_url, api_online)
combined_logs: list[str] = []
if st.session_state["ui_logs"]:
    combined_logs.append("── FRONTEND PIPELINE EVENTS ──────────────────────────────────────────")
    combined_logs.extend(st.session_state["ui_logs"])
if backend_logs:
    if combined_logs:
        combined_logs.append("")
    combined_logs.append("── BACKEND ENGINE & VRAM TELEMETRY ───────────────────────────────────")
    combined_logs.extend(backend_logs)

if not combined_logs:
    combined_logs = ["[IDLE] Pipeline standing by. No events recorded in session buffer."]

escaped_console = html.escape("\n".join(combined_logs[-int(tail_limit) :]))
st.markdown(
    f"""
    <div class="console-header-bar">
        <span class="console-title">CICERO // DIAGNOSTIC RING BUFFER</span>
        <span class="console-meta">ENDPOINT: {html.escape(api_url)} &nbsp;·&nbsp; TAIL: {int(tail_limit)} LINES</span>
    </div>
    <pre class="console-pre">{escaped_console}</pre>
    """,
    unsafe_allow_html=True,
)
