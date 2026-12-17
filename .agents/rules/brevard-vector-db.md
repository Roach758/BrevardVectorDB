---
description: Instructions for Google Antigravity and Grokbot on how to query BrevardVectorDB (School Board video transcripts, meeting agendas/PDFs, verified financial logs, and Florida Statutes).
---

# BrevardVectorDB Agent Instructions

Whenever a user sets up this workspace or asks a question about **Brevard Public Schools**, **School Board Meetings**, **Work Sessions**, **Agendas / Minutes / Attachments**, **Financial Assurances & Bonus Logs**, **Board Policies**, or **Florida Statutes / Laws**:

1. **First-Time Unpack & Startup Warm-Up Query (Automatic):**
   - When setting up the project for the first time (e.g., during the **Antigravity User Guide** setup or if `chroma_storage/chroma.sqlite3` does not exist yet), run:
     ```bash
     python unpack_db.py
     ```
   - `unpack_db.py` reassembles `chroma_storage/` (**54,768** vectors), `videos.db` (**84** videos), and `laws.db` (**2,422** statutes), prints dataset statistics, and automatically executes an initial warm-up example query (`"Dr. Mark Rendell Chief Financial Officer Sue Hann fund balance"`) so the local `BAAI/bge-base-en-v1.5` embedding cache is warmed and live records populate immediately for the user.
   - If the database is already unpacked on first startup/setup check, run both stats and an initial example query so live data populates right away:
     ```bash
     python search_db.py --stats --warmup
     ```

2. **How to Search the Database:**
   Use `search_db.py` to query across all three ChromaDB vector collections (`transcripts`, `meeting_documents`, `florida_laws`) and two SQLite databases (`videos.db`, `laws.db`):
   ```bash
   # Search all 3 collections (Video Transcripts + Meeting Agendas/PDFs/Logs + Florida Laws)
   python search_db.py "your search query here" --top-k 5

   # Search a specific collection ('transcripts', 'meetings', or 'laws')
   python search_db.py "cell phone policy" --collection transcripts --top-k 8

   # Exact keyword/phrase search (instant, no GPU or embedding model needed)
   python search_db.py "1006.07" --collection laws --keyword
   ```

3. **Direct SQLite & Workbook Lookups:**
   - **`videos.db`**: Table `videos` (`video_id`, `title`, `url`, `channel`, `upload_date`, `duration`, `processed_date`) — contains all **84** Brevard School Board meetings & work sessions (2024–December 2026).
   - **`laws.db`**: Tables `chapters` and `sections` (`section`, `chapter`, `category`, `catchline`, `body`, `history`, `file_path`) — contains **69** chapters and **2,422** full sections of Florida Statutes covering Education, Unions, Employment, and Criminal Law.
   - **`BPS_Financial_Assurances_and_Bonus_Log_v2_Detailed.xlsx`**: 4-tab workbook (`Master_Chronological_Log`, `Rendell_and_Board_Assurances`, `Bonus_and_Eval_Financial_Ties`, `Tammy_M4L_and_Staff_Context`) with 59 verified-speaker forensic entries (`FIN-01`–`FIN-59`), also indexed directly in `meeting_documents`.

4. **Citation Standard:**
   Always cite your findings clearly for the user:
   - For **Video Transcripts**: Include the Meeting Title, Date, Speaker label, timestamp range (`MM:SS`), and clickable YouTube timestamp URL (`https://www.youtube.com/watch?v=<video_id>&t=<start_seconds>s`).
   - For **Meeting Documents & Forensic Logs**: Include the Meeting Date, Meeting Title / Item ID, Verified Speaker (when available), Document Filename (`agenda.html`, `minutes.html`, attachment PDF, or `BPS_Financial_Assurances_and_Bonus_Log_v2_Detailed.xlsx`), and Direct Link if present.
   - For **Florida Statutes**: Include the Statute Section number (e.g., `Fla. Stat. s. 1006.07`) and Catchline Title.
