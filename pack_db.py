"""
pack_db.py — Rebuilds the split database archive in `db_archive/brevard_vector_db.zip.part*`
(80 MB chunks, well under GitHub's 100 MB per-file limit) containing:
  - `chroma_storage/` (all 3 vector collections)
  - `videos.db`       (all ingested school board video metadata)
  - `laws.db`         (all Florida Statute chapters & sections)
"""

import os
from pathlib import Path
import zipfile

BASE_DIR = Path(__file__).resolve().parent
ARCHIVE_DIR = BASE_DIR / "db_archive"
PART_SIZE_BYTES = 80 * 1024 * 1024  # 80 MB per part (< 100 MB GitHub limit)


def pack_database() -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    temp_zip = BASE_DIR / "_temp_pack_brevard_vector_db.zip"

    targets = [
        BASE_DIR / "videos.db",
        BASE_DIR / "laws.db",
        BASE_DIR / "chroma_storage",
    ]
    for t in targets:
        if not t.exists():
            raise FileNotFoundError(f"Required database path missing: {t}")

    print("======================================================================")
    print(" Building compressed BrevardVectorDB bundle...")
    print("======================================================================")
    try:
        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for target in targets:
                if target.is_file():
                    arcname = target.relative_to(BASE_DIR).as_posix()
                    print(f"  -> Adding {arcname} ({target.stat().st_size / (1024 * 1024):.1f} MB)...")
                    zf.write(target, arcname=arcname)
                elif target.is_dir():
                    for root, _, files in os.walk(target):
                        for fname in sorted(files):
                            if fname.endswith(("-wal", "-shm", ".lock")):
                                continue
                            fpath = Path(root) / fname
                            arcname = fpath.relative_to(BASE_DIR).as_posix()
                            print(f"  -> Adding {arcname} ({fpath.stat().st_size / (1024 * 1024):.1f} MB)...")
                            zf.write(fpath, arcname=arcname)

        total_zip_mb = temp_zip.stat().st_size / (1024 * 1024)
        print(f"  -> Compressed zip size: {total_zip_mb:.1f} MB")

        # Remove old split parts before writing fresh parts
        for old_part in ARCHIVE_DIR.glob("brevard_vector_db.zip.part*"):
            old_part.unlink()

        part_num = 1
        with open(temp_zip, "rb") as src:
            while True:
                chunk = src.read(PART_SIZE_BYTES)
                if not chunk:
                    break
                part_path = ARCHIVE_DIR / f"brevard_vector_db.zip.part{part_num:03d}"
                with open(part_path, "wb") as dst:
                    dst.write(chunk)
                print(f"  -> Wrote {part_path.name} ({len(chunk) / (1024 * 1024):.1f} MB)")
                part_num += 1

        print("======================================================================")
        print(f" [SUCCESS] Packed {part_num - 1} archive parts into 'db_archive/'!")
        print("======================================================================")
    finally:
        if temp_zip.exists():
            temp_zip.unlink()


if __name__ == "__main__":
    pack_database()
