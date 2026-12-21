"""Remote PDF store: an S3-compatible bucket (Cloudflare R2) with the storage folder as its cache.

Off (``STORAGE_REMOTE`` unset or empty) everything stays local, exactly as before: ``local_pdf`` is
``core.pdf.resolve_in_storage`` under ``STORAGE_BASE_DIR`` and ``upload_pdf`` does nothing.

On (``STORAGE_REMOTE=s3``) the bucket is the source and ``STORAGE_BASE_DIR`` keeps a copy of every
PDF read so far. The DB ``file_path`` does not change: the object key is ``<prefix><name>``, where
``name`` is the path under the storage folder in ``/`` form (``object_name``), never Unicode-
normalized — some stored names have decomposed (NFD) Hangul and must keep it.

- ``remote_settings()``: the remote settings, None when off. A wrong setting is
  ``StorageConfigError``; commands and web features check it before they start, and turn it into
  their own "not ready" (``collect``: exit 1, ``tag``/``pdfs``: 4, web: ``NotReady``).
- ``local_pdf(relative)``: the one entry for reading a PDF. Same confinement as
  ``resolve_in_storage`` (outside the folder or not ``.pdf`` → ``PDFNotFound(NOT_IN_STORAGE)``); a
  file in the folder is returned as it is (never checked again); a missing one is
  ``PDFNotFound(FILE_MISSING)`` when off, and downloaded when on (missing in the bucket too →
  ``FILE_MISSING``). Blocking: call it from a thread, not from an event loop.
- ``upload_pdf(relative, path)``: one PUT with ``Content-MD5`` when on, nothing when off.
- ``put_file``, ``download_to``, ``remote_listing``, ``object_name``, ``etag_matches``: what the
  ``pdfs`` commands use.

Any other remote failure (connection, permission, a short or corrupt download) is
``StorageUnavailable``. Its text names the operation and the error code only: never the access
keys or the endpoint (which holds the account id), and it is raised without the boto exception
attached. ``boto3`` is imported only when a client is made, so commands that do not use the bucket
and a run without a command never load it.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import secrets
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional, Union
from urllib.parse import urlsplit

from research_desk.core import settings

logger = logging.getLogger(__name__)

StrPath = Union[str, os.PathLike]

REMOTE_S3 = "s3"
DEFAULT_REGION = "auto"           # Cloudflare R2's region name
DEFAULT_PREFIX = "pdf/"

SETTING_NAMES = ("STORAGE_REMOTE", "STORAGE_S3_ENDPOINT", "STORAGE_S3_BUCKET",
                 "STORAGE_S3_ACCESS_KEY_ID", "STORAGE_S3_SECRET_ACCESS_KEY", "STORAGE_S3_REGION",
                 "STORAGE_S3_PREFIX")
REQUIRED_WHEN_ON = ("STORAGE_S3_ENDPOINT", "STORAGE_S3_BUCKET", "STORAGE_S3_ACCESS_KEY_ID",
                    "STORAGE_S3_SECRET_ACCESS_KEY")
# http:// is allowed only for a store on this PC (a rehearsal with a local S3-compatible server).
LOCAL_HOSTS = ("127.0.0.1", "localhost")

# The client: fixed, not settings. Retries are botocore's "standard" mode; the pool is larger than
# the most uploads ``pdfs push`` runs at once (MAX_PUSH_CONCURRENCY in collector/archive.py).
CONNECT_TIMEOUT_S = 10
READ_TIMEOUT_S = 60
MAX_RETRIES = 5
MAX_POOL_CONNECTIONS = 40
CHUNK_BYTES = 1024 * 1024
_QUIET_LOGGERS = ("boto3", "botocore", "urllib3", "s3transfer")

# ── texts ────────────────────────────────────────────────────────────────────
CONFIG_PREFIX = "PDF 보관소 설정 오류: "
REMOTE_UNKNOWN = "STORAGE_REMOTE는 비워 두거나 s3여야 합니다"
REQUIRED_MISSING = "{name} 값이 없습니다(STORAGE_REMOTE=s3이면 필요합니다)"
ENDPOINT_INVALID = ("STORAGE_S3_ENDPOINT는 https://<호스트>[:포트] 모양이어야 합니다"
                    "(경로·사용자 정보 없이. http://는 127.0.0.1·localhost만)")
BUCKET_INVALID = "STORAGE_S3_BUCKET은 영문 소문자·숫자·하이픈·점으로 된 3~63자여야 합니다"
REGION_INVALID = "STORAGE_S3_REGION은 영문 소문자·숫자·하이픈이어야 합니다(R2는 auto)"
PREFIX_INVALID = "STORAGE_S3_PREFIX는 비어 있지 않은 폴더 이름이어야 합니다(예: pdf/)"
REMOTE_OFF = "원격 보관소가 꺼져 있습니다(STORAGE_REMOTE=s3가 아닙니다)"
BOTO3_MISSING = "boto3가 설치되어 있지 않습니다(pip install -r requirements.txt)"

UNAVAILABLE = "PDF 보관소 요청이 실패했습니다: {operation} ({detail})"
SHORT_DOWNLOAD = "받은 크기가 보관소가 알려 준 크기와 다릅니다"
CORRUPT_DOWNLOAD = "받은 내용의 지문(md5)이 보관소의 ETag와 다릅니다"
STORED_DIFFERS = "보관소가 돌려준 ETag가 올린 파일의 md5와 다릅니다"

_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_REGION_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_MISSING_CODES = ("NoSuchKey", "NotFound", "404")


class StorageConfigError(Exception):
    """A remote store setting is wrong or missing. ``str()``: one Korean line naming the variable,
    never its value."""

    def __init__(self, detail: str):
        super().__init__(CONFIG_PREFIX + detail)
        self.detail = detail


class StorageUnavailable(Exception):
    """The remote store could not be used just now (connection, permission, a short or corrupt
    download). ``str()`` names the operation and the error code; no key, no endpoint."""


@dataclass(frozen=True)
class RemoteSettings:
    """The remote store settings, checked. Secrets and the endpoint stay out of ``repr``."""
    endpoint: str = field(repr=False)
    bucket: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    region: str
    prefix: str                     # "<folder>/": never empty, always one trailing slash


# ── settings ─────────────────────────────────────────────────────────────────

def _value(name: str) -> str:
    return (settings.optional(name) or "").strip()


def remote_settings() -> Optional[RemoteSettings]:
    """The remote store settings; None when ``STORAGE_REMOTE`` is unset or empty (local only).

    StorageConfigError when ``STORAGE_REMOTE`` is something other than ``s3`` (any case), or it is
    ``s3`` and a value is missing or malformed. Values are read with surrounding spaces removed;
    empty ``STORAGE_S3_REGION`` / ``STORAGE_S3_PREFIX`` mean their defaults (``auto``, ``pdf/``).
    Read at every call: nothing is kept between calls.
    """
    mode = _value("STORAGE_REMOTE").lower()
    if not mode:
        return None
    if mode != REMOTE_S3:
        raise StorageConfigError(REMOTE_UNKNOWN)
    values = {}
    for name in REQUIRED_WHEN_ON:
        values[name] = _value(name)
        if not values[name]:
            raise StorageConfigError(REQUIRED_MISSING.format(name=name))
    bucket = values["STORAGE_S3_BUCKET"]
    if not _BUCKET_RE.fullmatch(bucket):
        raise StorageConfigError(BUCKET_INVALID)
    region = _value("STORAGE_S3_REGION") or DEFAULT_REGION
    if not _REGION_RE.fullmatch(region):
        raise StorageConfigError(REGION_INVALID)
    return RemoteSettings(
        endpoint=_check_endpoint(values["STORAGE_S3_ENDPOINT"]),
        bucket=bucket,
        access_key_id=values["STORAGE_S3_ACCESS_KEY_ID"],
        secret_access_key=values["STORAGE_S3_SECRET_ACCESS_KEY"],
        region=region,
        prefix=_check_prefix(_value("STORAGE_S3_PREFIX") or DEFAULT_PREFIX),
    )


def _check_endpoint(raw: str) -> str:
    """``scheme://host[:port]``: https, or http only for 127.0.0.1 / localhost."""
    try:
        parts = urlsplit(raw)
        parts.port   # a malformed port raises ValueError
    except ValueError:
        raise StorageConfigError(ENDPOINT_INVALID) from None
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if (scheme not in ("https", "http") or not host or "@" in parts.netloc
            or parts.path not in ("", "/") or parts.query or parts.fragment):
        raise StorageConfigError(ENDPOINT_INVALID)
    if scheme == "http" and host not in LOCAL_HOSTS:
        raise StorageConfigError(ENDPOINT_INVALID)
    return f"{scheme}://{parts.netloc}"


def _check_prefix(raw: str) -> str:
    """``raw`` as ``<folder>/``: no empty, ``.`` or ``..`` part and no backslash."""
    folder = raw.strip().strip("/")
    if not folder or "\\" in folder or any(part in ("", ".", "..") for part in folder.split("/")):
        raise StorageConfigError(PREFIX_INVALID)
    return folder + "/"


def _required_remote() -> RemoteSettings:
    remote = remote_settings()
    if remote is None:
        raise StorageConfigError(REMOTE_OFF)
    return remote


# ── where a PDF is ───────────────────────────────────────────────────────────

def _locate(relative: StrPath) -> tuple[Path, str]:
    """(the resolved local path, the object name) of ``relative`` under ``STORAGE_BASE_DIR``.

    The confinement is ``resolve_in_storage``'s: outside the folder or not ``.pdf`` →
    PDFNotFound(NOT_IN_STORAGE). The name is the path under the folder in ``/`` form, taken from
    the path as written (no symlink or on-disk letter case), so the same row gives the same key on
    every PC whether or not the file is there yet.
    """
    from research_desk.core import pdf

    root = settings.storage_base_dir().resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != ".pdf":
        raise pdf.PDFNotFound(pdf.NOT_IN_STORAGE)
    written = Path(os.path.abspath(root / relative))
    inside = written if written.is_relative_to(root) and written != root else path
    return path, inside.relative_to(root).as_posix()


def object_name(relative: StrPath) -> str:
    """The name of ``relative`` (a DB ``file_path``) under the prefix; PDFNotFound(NOT_IN_STORAGE)
    when it fails the confinement."""
    return _locate(relative)[1]


def local_pdf(relative: StrPath) -> Path:
    """The local path of the PDF at ``relative`` under STORAGE_BASE_DIR; downloaded first when the
    remote store is on and the file is not in the folder yet.

    PDFNotFound(NOT_IN_STORAGE): outside the folder or not ``.pdf``. PDFNotFound(FILE_MISSING): not
    in the folder (or a folder of that name) and, with the remote on, not in the bucket either.
    StorageConfigError: a wrong remote setting (checked first, even for a file in the folder).
    StorageUnavailable: the bucket could not be read. Two threads asking for the same missing file
    download it once: the second waits, then finds the file.
    """
    from research_desk.core import pdf

    remote = remote_settings()
    path, name = _locate(relative)
    if path.is_file():
        return path
    if remote is None or path.exists():
        raise pdf.PDFNotFound(pdf.FILE_MISSING)
    with _key_lock(path):
        if path.is_file():
            return path
        if path.exists():
            raise pdf.PDFNotFound(pdf.FILE_MISSING)
        _fetch(remote, name, path)
    return path


def upload_pdf(relative: StrPath, path: StrPath) -> None:
    """Upload the file at ``path`` as the object of ``relative`` when the remote store is on (one
    PUT with Content-MD5); nothing when it is off."""
    if remote_settings() is None:
        return
    put_file(object_name(relative), Path(path))


# ── per-file locks ───────────────────────────────────────────────────────────

_KEY_LOCKS: dict[str, list] = {}       # normalized path → [lock, users]
_KEY_LOCKS_GUARD = threading.Lock()


@contextmanager
def _key_lock(path: Path) -> Iterator[None]:
    """One lock per local file for this process; dropped when nobody holds or waits for it."""
    key = os.path.normcase(str(path))
    with _KEY_LOCKS_GUARD:
        entry = _KEY_LOCKS.setdefault(key, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _KEY_LOCKS_GUARD:
            entry[1] -= 1
            if entry[1] == 0:
                del _KEY_LOCKS[key]


# ── the bucket ───────────────────────────────────────────────────────────────

_CLIENTS: dict[tuple, object] = {}
_CLIENTS_LOCK = threading.Lock()


def reset_clients() -> None:
    """Forget the clients made so far (tests; a changed setting needs a restart otherwise)."""
    with _CLIENTS_LOCK:
        _CLIENTS.clear()


def _build_client(remote: RemoteSettings):
    """A boto3 S3 client for ``remote`` (boto3 is imported here, on first use)."""
    import boto3
    from botocore.config import Config

    for name in _QUIET_LOGGERS:   # not even with -v: their DEBUG lines carry headers and URLs
        logging.getLogger(name).setLevel(logging.WARNING)
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        # botocore ≥ 1.36 adds CRC32 checksums to every PUT and validates them on GET by default;
        # S3-compatible stores differ there. Only when an operation requires it; the integrity
        # check is our own Content-MD5 on PUT and md5 = ETag after GET.
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        connect_timeout=CONNECT_TIMEOUT_S,
        read_timeout=READ_TIMEOUT_S,
        retries={"max_attempts": MAX_RETRIES, "mode": "standard"},
        max_pool_connections=MAX_POOL_CONNECTIONS,
        ignore_configured_endpoint_urls=True,
    )
    return boto3.session.Session().client(
        "s3",
        endpoint_url=remote.endpoint,
        region_name=remote.region,
        aws_access_key_id=remote.access_key_id,
        aws_secret_access_key=remote.secret_access_key,
        config=config,
    )


def _client(remote: RemoteSettings):
    """One client per settings for the whole process (boto3 clients are thread-safe)."""
    key = (remote.endpoint, remote.region, remote.access_key_id, remote.secret_access_key)
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            try:
                client = _build_client(remote)
            except ImportError:
                raise StorageConfigError(BOTO3_MISSING) from None
            except Exception as exc:
                raise _unavailable(remote, "client", exc) from None
            _CLIENTS[key] = client
    return client


def _mask(text: str, remote: RemoteSettings) -> str:
    """``text`` with the access keys and the endpoint (and its host) replaced by ***."""
    host = urlsplit(remote.endpoint).hostname or ""
    for secret in (remote.secret_access_key, remote.access_key_id, remote.endpoint, host):
        if secret:
            text = text.replace(secret, "***")
    return text


def _error_code(exc: BaseException) -> tuple[str, Optional[int]]:
    """(the S3 error code, the HTTP status) of a botocore ClientError; ("", None) otherwise."""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return "", None
    code = str((response.get("Error") or {}).get("Code") or "")[:64]
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return code, status if isinstance(status, int) else None


def _unavailable(remote: RemoteSettings, operation: str, exc: Optional[BaseException] = None,
                 reason: str = "") -> StorageUnavailable:
    """StorageUnavailable for ``operation``: the exception's class and error code, or ``reason``."""
    if exc is not None:
        code, status = _error_code(exc)
        detail = " ".join(part for part in (
            type(exc).__name__, code, f"HTTP {status}" if status else "") if part)
    else:
        detail = reason
    return StorageUnavailable(_mask(UNAVAILABLE.format(operation=operation, detail=detail), remote))


def _is_missing(exc: BaseException) -> bool:
    """A missing object (not a missing bucket: that is a setting problem, not a missing file)."""
    code, _ = _error_code(exc)
    return code in _MISSING_CODES


def _clean_etag(value) -> str:
    """An ETag without its double quotes, in lower case."""
    return str(value or "").strip().strip('"').lower()


def etag_matches(etag: str, md5_hex: str) -> bool:
    """Whether a (cleaned) ETag is the md5 of the content. A multipart ETag (``…-N``) is no md5,
    so it never matches."""
    etag = _clean_etag(etag)
    return "-" not in etag and etag == md5_hex.lower()


def file_md5(path: StrPath) -> bytes:
    """The raw 16-byte md5 of the file, read in chunks."""
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.digest()


def put_file(name: str, path: StrPath, md5: Optional[bytes] = None) -> str:
    """Upload the file at ``path`` as ``<prefix><name>``: one ``put_object`` with the file handle,
    ``ContentLength`` and ``ContentMD5`` (base64 of the raw md5; the store refuses content that
    differs). Returns the stored ETag, which must be the md5.

    ``md5``: the raw digest if already computed. StorageConfigError when the remote is off.
    """
    remote = _required_remote()
    path = Path(path)
    digest = md5 if md5 is not None else file_md5(path)
    size = path.stat().st_size
    client = _client(remote)
    with open(path, "rb") as body:
        try:
            response = client.put_object(
                Bucket=remote.bucket,
                Key=remote.prefix + name,
                Body=body,
                ContentLength=size,
                ContentMD5=base64.b64encode(digest).decode("ascii"),
                ContentType="application/pdf",
            )
        except Exception as exc:
            raise _unavailable(remote, "put_object", exc) from None
    etag = _clean_etag(response.get("ETag"))
    if not etag_matches(etag, digest.hex()):
        raise _unavailable(remote, "put_object", reason=STORED_DIFFERS)
    return etag


def download_to(name: str, target: StrPath) -> int:
    """Download ``<prefix><name>`` to ``target`` (same checks as the cache); its size.

    PDFNotFound(FILE_MISSING) when there is no such object. StorageConfigError when the remote is
    off.
    """
    remote = _required_remote()
    target = Path(target)
    return _fetch(remote, name, target)


def _fetch(remote: RemoteSettings, name: str, target: Path) -> int:
    """Download into a temporary ``~<12 hex>.part`` beside ``target``, then ``os.replace``.

    The size must be the object's ContentLength and, for a single-PUT object, the md5 its ETag.
    Any failure removes the temporary file and leaves ``target`` as it was. When ``os.replace``
    is refused (Windows: another reader holds the file) and ``target`` is already there with the
    same size, that file is kept.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f"~{secrets.token_hex(6)}.part"
    try:
        size = _download(remote, name, temp)
        try:
            os.replace(temp, target)
        except PermissionError:
            if not (target.is_file() and target.stat().st_size == size):
                raise
        logger.debug("downloaded from the remote store: %s (%d bytes)", name, size)
        return size
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            logger.warning("could not remove a temporary download file: %s", temp.name)


def _download(remote: RemoteSettings, name: str, temp: Path) -> int:
    from research_desk.core import pdf

    client = _client(remote)
    try:
        response = client.get_object(Bucket=remote.bucket, Key=remote.prefix + name)
    except Exception as exc:
        if _is_missing(exc):
            raise pdf.PDFNotFound(pdf.FILE_MISSING) from None
        raise _unavailable(remote, "get_object", exc) from None
    expected = response.get("ContentLength")
    etag = _clean_etag(response.get("ETag"))
    body = response["Body"]
    digest = hashlib.md5()
    size = 0
    try:
        chunks = body.iter_chunks(CHUNK_BYTES)
        with open(temp, "xb") as out:
            while True:
                try:
                    chunk = next(chunks)
                except StopIteration:
                    break
                except Exception as exc:
                    raise _unavailable(remote, "get_object", exc) from None
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    finally:
        _close(body)
    if not isinstance(expected, int) or size != expected:
        raise _unavailable(remote, "get_object", reason=SHORT_DOWNLOAD)
    if "-" not in etag and etag != digest.hexdigest():
        raise _unavailable(remote, "get_object", reason=CORRUPT_DOWNLOAD)
    return size


def _close(body) -> None:
    try:
        body.close()
    except Exception:
        pass


def remote_listing(progress: Optional[Callable[[int], None]] = None) -> dict[str, tuple[int, str]]:
    """Every object under the prefix: name (key without the prefix, as stored) → (size, ETag
    without quotes, lower case).

    Pages through ``list_objects_v2`` with botocore's paginator, which asks for URL-encoded keys and
    decodes them itself (``EncodingType`` is never passed here, or the keys would come back still
    encoded). ``progress(n)`` is called after each page with the count so far.
    StorageConfigError when the remote is off; StorageUnavailable when a page cannot be read.
    """
    remote = _required_remote()
    client = _client(remote)
    listing: dict[str, tuple[int, str]] = {}
    try:
        pages = client.get_paginator("list_objects_v2").paginate(
            Bucket=remote.bucket, Prefix=remote.prefix)
        for page in pages:
            for item in page.get("Contents") or ():
                key = item["Key"]
                if not key.startswith(remote.prefix) or key == remote.prefix:
                    continue
                listing[key[len(remote.prefix):]] = (int(item["Size"]), _clean_etag(item.get("ETag")))
            if progress is not None:
                progress(len(listing))
    except StorageUnavailable:
        raise
    except Exception as exc:
        raise _unavailable(remote, "list_objects_v2", exc) from None
    return listing
