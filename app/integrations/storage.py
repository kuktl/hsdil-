"""Where photos, horoscopes and ID proofs are kept.

STORAGE_PROVIDER=local     files under UPLOAD_DIR on this machine (development and tests)
STORAGE_PROVIDER=supabase  a private Supabase Storage bucket (servers: their own disk is wiped on every deploy)

Files are never public: the API reads them and serves them only to people allowed to see them.
"""

import threading
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import settings
from app.errors import AppError
from app.logger import log


class StorageError(AppError):
    def __init__(self) -> None:
        super().__init__(502, "STORAGE_FAILED", "We couldn't reach file storage right now. Please try again.")


def save(key: str, data: bytes) -> None:
    if _remote():
        _supabase_save(key, data)
    else:
        _local_save(key, data)


def read(key: str) -> bytes | None:
    if not _remote():
        return _local_read(key)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    data = _supabase_read(key)
    if data is not None:
        _cache.put(key, data)
    return data


def exists(key: str) -> bool:
    """Asks storage itself (never the memory cache), e.g. to confirm a file really is gone."""
    return _supabase_read(key) is not None if _remote() else _path(key).is_file()


def delete(key: str) -> None:
    if _remote():
        _cache.drop(key)
        _supabase_delete(key)
    else:
        _local_delete(key)


def _remote() -> bool:
    return settings.STORAGE_PROVIDER == "supabase"


# --- Local folder -------------------------------------------------------------------------

_ROOT = Path(settings.UPLOAD_DIR).resolve()


def _path(key: str) -> Path:
    path = (_ROOT / key).resolve()
    if _ROOT not in path.parents:
        raise ValueError(f"invalid storage key {key!r}")
    return path


def _local_save(key: str, data: bytes) -> None:
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _local_read(key: str) -> bytes | None:
    path = _path(key)
    return path.read_bytes() if path.is_file() else None


def _local_delete(key: str) -> None:
    _path(key).unlink(missing_ok=True)


# --- Memory cache for remote files -------------------------------------------------------


class _ByteCache:
    """The most recently read files, up to STORAGE_CACHE_MB. Safe because a key is never reused for
    different content: every upload gets a new random key, and replacing a file deletes the old key."""

    def __init__(self, limit_bytes: int) -> None:
        self._limit = limit_bytes
        self._size = 0
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()  # sync endpoints run on several threads

    def get(self, key: str) -> bytes | None:
        with self._lock:
            data = self._items.get(key)
            if data is not None:
                self._items.move_to_end(key)
            return data

    def put(self, key: str, data: bytes) -> None:
        if len(data) > self._limit // 4:  # one big file must not push out everything else
            return
        with self._lock:
            self._drop(key)
            self._items[key] = data
            self._size += len(data)
            while self._size > self._limit:
                _, old = self._items.popitem(last=False)
                self._size -= len(old)

    def drop(self, key: str) -> None:
        with self._lock:
            self._drop(key)

    def _drop(self, key: str) -> None:
        old = self._items.pop(key, None)
        if old is not None:
            self._size -= len(old)


_cache = _ByteCache(settings.STORAGE_CACHE_MB * 1024 * 1024)


# --- Supabase Storage ---------------------------------------------------------------------

_client: httpx.Client | None = None


def _http() -> httpx.Client:
    """One shared client, so connections to Supabase are reused instead of reopened per file."""
    global _client
    if _client is None:
        key = settings.SUPABASE_SERVICE_KEY
        _client = httpx.Client(
            base_url=f"{settings.SUPABASE_URL.rstrip('/')}/storage/v1",
            headers={"Authorization": f"Bearer {key}", "apikey": key},
            timeout=30,
        )
    return _client


def _object_url(key: str) -> str:
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise ValueError(f"invalid storage key {key!r}")
    return f"/object/{quote(settings.SUPABASE_BUCKET)}/{quote(key)}"


def _call(method: str, url: str, **kw) -> httpx.Response:
    try:
        return _http().request(method, url, **kw)
    except httpx.HTTPError as e:
        log.error("STORAGE", f"Supabase Storage {method} failed: {type(e).__name__}")
        raise StorageError() from e


def _missing(r: httpx.Response) -> bool:
    # Supabase answers a missing object with 404, or 400 and statusCode "404" in the body.
    return r.status_code == 404 or (r.status_code == 400 and '"404"' in r.text)


def _supabase_save(key: str, data: bytes) -> None:
    r = _call(
        "POST",
        _object_url(key),
        content=data,
        headers={"x-upsert": "true", "Content-Type": "application/octet-stream"},
    )
    if r.status_code >= 400:
        log.error("STORAGE", f"Supabase Storage refused to save {key}: {r.status_code} {r.text[:200]}")
        raise StorageError()


def _supabase_read(key: str) -> bytes | None:
    r = _call("GET", _object_url(key))
    if r.status_code == 200:
        return r.content
    if _missing(r):
        return None
    log.error("STORAGE", f"Supabase Storage refused to read {key}: {r.status_code} {r.text[:200]}")
    raise StorageError()


def _supabase_delete(key: str) -> None:
    # Deletes run after the database change is saved, so a storage hiccup must not fail the
    # request: the record is already gone and the file is unreachable. Log it to tidy up later.
    try:
        r = _call("DELETE", _object_url(key))
    except StorageError:
        log.warn("STORAGE", f"Couldn't delete {key} from Supabase Storage (left behind)")
        return
    if r.status_code >= 400 and not _missing(r):
        log.warn("STORAGE", f"Supabase Storage didn't delete {key}: {r.status_code} {r.text[:200]} (left behind)")
