"""Where uploaded files (profile photos) are kept.

Now:    a folder on the server's disk (UPLOAD_DIR in .env, default "uploads", never in Git).
Later:  Supabase Storage, before going live. A hosted server's disk is wiped on every
        redeploy, so only this file will change; the rest of the app just calls
        save / read / delete with a "key" like "profiles/12/3f9c….jpg".
"""

from pathlib import Path

from app.config import settings

_ROOT = Path(settings.UPLOAD_DIR).resolve()


def _path(key: str) -> Path:
    path = (_ROOT / key).resolve()
    if _ROOT not in path.parents:  # never step outside the upload folder
        raise ValueError(f"bad storage key {key!r}")
    return path


def save(key: str, data: bytes) -> None:
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def read(key: str) -> bytes | None:
    path = _path(key)
    return path.read_bytes() if path.is_file() else None


def delete(key: str) -> None:
    _path(key).unlink(missing_ok=True)
