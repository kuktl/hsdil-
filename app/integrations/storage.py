"""File storage for uploads, keyed by relative path. Local disk under UPLOAD_DIR."""

from pathlib import Path

from app.config import settings

_ROOT = Path(settings.UPLOAD_DIR).resolve()


def _path(key: str) -> Path:
    path = (_ROOT / key).resolve()
    if _ROOT not in path.parents:
        raise ValueError(f"invalid storage key {key!r}")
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
