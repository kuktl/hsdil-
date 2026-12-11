"""Create the private Supabase Storage bucket, and optionally copy the local uploads into it.

Needs SUPABASE_URL and SUPABASE_SERVICE_KEY in .env (Supabase dashboard > Project Settings > API).

    python -m scripts.setup_storage            create the bucket if it isn't there (safe to run again)
    python -m scripts.setup_storage --copy     also copy every file under UPLOAD_DIR into the bucket

Then set STORAGE_PROVIDER=supabase and restart the server. Copying is safe to repeat: files
are overwritten with the same content. Local files are left in place.
"""

import sys
from pathlib import Path

from app.config import settings
from app.integrations import storage

# The largest file the API accepts is an 8 MB ID proof; anything bigger is refused by Supabase too.
_FILE_SIZE_LIMIT = 8 * 1024 * 1024


def ensure_bucket() -> None:
    bucket = settings.SUPABASE_BUCKET
    http = storage._http()
    r = http.get(f"/bucket/{bucket}")
    if r.status_code == 200:
        if r.json().get("public"):
            sys.exit(f"Bucket {bucket!r} is PUBLIC. Make it private in the Supabase dashboard first.")
        print(f"Bucket {bucket!r} already exists (private).")
        return
    r = http.post("/bucket", json={"id": bucket, "name": bucket, "public": False, "file_size_limit": _FILE_SIZE_LIMIT})
    if r.status_code >= 400:
        sys.exit(f"Couldn't create bucket {bucket!r}: {r.status_code} {r.text[:300]}")
    print(f"Created private bucket {bucket!r}.")


def copy_uploads() -> None:
    root = Path(settings.UPLOAD_DIR).resolve()
    files = [p for p in root.rglob("*") if p.is_file()] if root.is_dir() else []
    for n, path in enumerate(files, 1):
        key = path.relative_to(root).as_posix()
        storage._supabase_save(key, path.read_bytes())
        if storage._supabase_read(key) != path.read_bytes():
            sys.exit(f"Copied {key} but it reads back differently; stopping.")
        print(f"  {n}/{len(files)}  {key}")
    print(f"Copied {len(files)} file(s) from {root}.")


def main() -> int:
    if not (settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY):
        print("Set SUPABASE_URL and SUPABASE_SERVICE_KEY in .env first (Project Settings > API in Supabase).")
        return 1
    ensure_bucket()
    if "--copy" in sys.argv:
        copy_uploads()
    print("Done. To use it, set STORAGE_PROVIDER=supabase in .env and restart the server.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
