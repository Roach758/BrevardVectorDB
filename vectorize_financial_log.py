"""
vectorize_financial_log.py — Embeds BPS_Financial_Assurances_and_Bonus_Log_v2_Detailed.xlsx
(including all verified speakers, forensic notes, timestamps, and links across tabs)
into the ChromaDB `meeting_documents` collection using BAAI/bge-base-en-v1.5.
"""

import csv
import os
import openpyxl
import torch
from sentence_transformers import SentenceTransformer

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
XLSX_NAME = "BPS_Financial_Assurances_and_Bonus_Log_v2_Detailed.xlsx"
XLSX_PATH = os.path.join(BASE_DIR, XLSX_NAME)
CSV_PATH = os.path.join(BASE_DIR, "BPS_Financial_Assurances_and_Bonus_Log.csv")
BGE_MODEL_NAME = "BAAI/bge-base-en-v1.5"

MAX_BODY_CHARS = 1500
OVERLAP_CHARS = 200


def load_bge_model() -> SentenceTransformer:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        return SentenceTransformer(BGE_MODEL_NAME, device=device, local_files_only=True)
    except Exception:
        return SentenceTransformer(BGE_MODEL_NAME, device=device)


def split_body(text: str, max_chars: int = MAX_BODY_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    text = text.strip()
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            for sep in ("\n", ". ", "; ", " | ", " "):
                pos = text.rfind(sep, start + max_chars // 2, end)
                if pos != -1:
                    end = pos + len(sep)
                    break
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return chunks


def read_log_entries() -> list[dict[str, str]]:
    tab_membership: dict[str, str] = {}
    rows: list[dict[str, str]] = []

    if os.path.exists(XLSX_PATH):
        wb = openpyxl.load_workbook(XLSX_PATH, data_only=True)
        for sname in wb.sheetnames[1:]:
            ws_sub = wb[sname]
            for r in range(2, ws_sub.max_row + 1):
                iid = ws_sub.cell(r, 1).value
                if iid:
                    tab_membership[str(iid).strip()] = sname

        ws = wb["Master_Chronological_Log"]
        headers = [str(ws.cell(1, c).value or "").strip() for c in range(1, ws.max_column + 1)]
        for r in range(2, ws.max_row + 1):
            iid = ws.cell(r, 1).value
            if not iid:
                continue
            entry = {
                headers[c - 1]: str(ws.cell(r, c).value if ws.cell(r, c).value is not None else "").strip()
                for c in range(1, len(headers) + 1)
            }
            entry["_sheet_tab"] = tab_membership.get(entry["Item_ID"], "Master_Chronological_Log")
            rows.append(entry)
        wb.close()
    elif os.path.exists(CSV_PATH):
        with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as f:
            for entry in csv.DictReader(f):
                clean = {k: str(v or "").strip() for k, v in entry.items()}
                clean["_sheet_tab"] = "Master_Chronological_Log"
                rows.append(clean)
    else:
        raise FileNotFoundError(f"Neither {XLSX_PATH} nor {CSV_PATH} exists.")

    return rows


def vectorize_financial_log() -> int:
    entries = read_log_entries()
    print(f"[INFO] Loaded {len(entries)} entries from {XLSX_NAME}")

    collection = db.get_meetings_collection()

    # Clean prior vectors for this workbook (idempotent re-runs)
    for fname in (XLSX_NAME, "BPS_Financial_Assurances_and_Bonus_Log.xlsx", "BPS_Financial_Assurances_and_Bonus_Log.csv"):
        existing = collection.get(where={"file_name": fname}, include=[])
        if existing and existing.get("ids"):
            collection.delete(ids=existing["ids"])
            print(f"[INFO] Replaced {len(existing['ids'])} existing chunks for {fname}")

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []

    # 1. Master overview index chunk
    speakers_summary = sorted({e["Verified_Speaker_Fill_In"] for e in entries if e.get("Verified_Speaker_Fill_In")})
    overview_doc = (
        f"[BPS Financial Assurances & Bonus Log ({XLSX_NAME}) | Master Overview Index | 59 Verified Entries (2024-06-11 to 2026-11-10)]\n"
        f"Workbook Tabs: Master_Chronological_Log (59 items), Rendell_and_Board_Assurances (38 items), "
        f"Bonus_and_Eval_Financial_Ties (8 items), Tammy_M4L_and_Staff_Context (13 items).\n"
        f"Summary: Forensic chronological log tracking Brevard Public Schools financial assurances, fund balance / reserve representations, "
        f"CFO Cindy Lesinski's tenure and sudden May 2026 resignation, Superintendent Dr. Mark Rendell's claim of abolishing the Chief Financial Officer "
        f"(CFO) position and performance bonus / evaluation financial ties, board member assurances, and public / staff warnings.\n"
        f"Verified Speakers ({len(speakers_summary)} unique attributions): " + "; ".join(speakers_summary)
    )
    ids.append("fin_log_v2_overview_0")
    documents.append(overview_doc)
    metadatas.append(
        {
            "file_name": XLSX_NAME,
            "file_path": XLSX_NAME,
            "file_type": "xlsx",
            "meeting_date": "2026-11-10",
            "meeting_title": "BPS Financial Assurances & Bonus Log (Master Index — 59 Verified Speaker Entries)",
            "item_id": "FIN-INDEX",
            "sheet_tab": "Master_Chronological_Log",
            "category": "Overview Index",
            "timestamp_or_page": "All Tabs",
            "verified_speaker": "Multiple Verified Speakers",
            "direct_url": XLSX_NAME,
            "chunk_index": 0,
            "total_chunks": 1,
        }
    )

    # 2. Individual entry chunks
    for e in entries:
        item_id = e.get("Item_ID", "")
        date_str = e.get("Date", "")
        category = e.get("Category", "")
        meeting_doc = e.get("Meeting_or_Document", "")
        ts_or_page = e.get("Timestamp_or_Page", "")
        raw_tag = e.get("Raw_Transcript_Tag", "")
        verified_speaker = e.get("Verified_Speaker_Fill_In", "")
        discussed = e.get("What_Is_Being_Discussed", "")
        forensic_hook = e.get("Why_Click_Forensic_Hook", "")
        verbatim_quote = e.get("Full_Verbatim_Quote", "")
        direct_url = e.get("Direct_URL_or_File", "")
        sheet_tab = e.get("_sheet_tab", "Master_Chronological_Log")

        header_prefix = (
            f"[BPS Financial Assurances & Bonus Log | {item_id} | Date: {date_str} | Tab: {sheet_tab} | "
            f"Category: {category} | Meeting/Document: {meeting_doc} | "
            f"Verified Speaker: {verified_speaker} | Timestamp/Page: {ts_or_page} | "
            f"Raw Tag: {raw_tag} | Direct Link: {direct_url}]"
        )
        body = (
            f"What Is Being Discussed: {discussed}\n"
            f"Forensic Significance & Notes: {forensic_hook}\n"
            f"Verbatim Quote / Official Record: {verbatim_quote}"
        )
        body_parts = split_body(body)
        total_parts = len(body_parts)

        for idx, part in enumerate(body_parts):
            part_label = f" (Part {idx + 1}/{total_parts})" if total_parts > 1 else ""
            full_chunk = f"{header_prefix}{part_label}\n{part}"
            chunk_id = f"fin_log_v2_{item_id.lower().replace('-', '_')}_{idx}"
            ids.append(chunk_id)
            documents.append(full_chunk)
            metadatas.append(
                {
                    "file_name": XLSX_NAME,
                    "file_path": XLSX_NAME,
                    "file_type": "xlsx",
                    "meeting_date": date_str,
                    "meeting_title": f"{item_id} · {meeting_doc} — Verified Speaker: {verified_speaker}",
                    "item_id": item_id,
                    "sheet_tab": sheet_tab,
                    "category": category,
                    "timestamp_or_page": ts_or_page,
                    "verified_speaker": verified_speaker,
                    "direct_url": direct_url,
                    "chunk_index": idx,
                    "total_chunks": total_parts,
                }
            )

    model = load_bge_model()
    print(f"[INFO] Embedding {len(documents)} chunks on device={model.device}...")
    embeddings = model.encode(
        documents,
        batch_size=32,
        normalize_embeddings=True,
        show_progress_bar=False,
    ).tolist()

    collection.add(
        ids=ids,
        documents=documents,
        embeddings=embeddings,
        metadatas=metadatas,
    )
    new_total = collection.count()
    print(f"[SUCCESS] Added {len(documents)} chunks from {XLSX_NAME} to 'meeting_documents'.")
    print(f"[STATS] 'meeting_documents' total vectors: {new_total:,}")
    return len(documents)


if __name__ == "__main__":
    vectorize_financial_log()
