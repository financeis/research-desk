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
  ``FILE_MISSING``). Blocking: call it from a thread, not from an event loop. Its download uses
  the CACHE client and ends, done or failed, within the caller's time budget: ``ROW_BUDGET`` (the
  default, the tagger: 45 s at most) or ``PATIENT_BUDGET`` (the web app, ``tag requeue``: 310 s at
  most) — ``cache_download_bound_s(budget)``.
- ``upload_pdf(relative, path)``: one PUT with ``Content-MD5`` when on, nothing when off.
- ``put_file``, ``download_to``, ``remote_listing``, ``object_name``, ``etag_matches``: what the
  ``pdfs`` commands use (the BULK client: generous timeouts and retries).
- ``check_bucket()``: one ``head_bucket`` for the ``doctor`` command (the PROBE client: one try,
  short waits).

Any other remote failure (connection, permission, a short, slow or corrupt download) is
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
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.util import find_spec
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

# The clients: fixed, not settings, one per settings and purpose. Retries are botocore's "standard"
# mode (each wait between tries ≤ min(1 s × 2^(try-1), 20 s), + at most 5 s when the store sends
# x-amz-retry-after).
#
# BULK — the pdfs commands (put_file, download_to, remote_listing) and the collector's upload:
# generous, so an 80 MB PUT through a slow uplink, or a proxy that holds the whole body before it
# answers, does not time out. Connect 10 s, each socket wait 60 s, 5 retries (6 tries). The pool is
# larger than the most uploads ``pdfs push`` runs at once (MAX_PUSH_CONCURRENCY in
# collector/archive.py).
BULK = "bulk"
CONNECT_TIMEOUT_S = 10
READ_TIMEOUT_S = 60
MAX_RETRIES = 5
MAX_POOL_CONNECTIONS = 40
#
# CACHE — local_pdf (the tagger, the web, tag requeue): one client, so a dead link is noticed within
# seconds whoever asks — connect 5 s, each socket wait 10 s, 1 retry (2 tries). How long a whole
# download may take is the caller's time budget (DownloadBudget, below): before each body piece
# (PIECE_BYTES) the download fails once the budget's deadline has passed since it started.
# Worst case with no byte arriving (cache_download_bound_s(budget)):
#   get_object until its headers: 2 tries × (connect 5 + first byte 10)              = 30 s
#     + the one wait between the tries ≤ min(1 × 2⁰, 20) + 5                          =  6 s → 36 s
#   the body: the deadline, then one piece that gets no byte for 10 s                → deadline + 10
#   a download ends within max(36, deadline + 10).
# Not bounded by this: name lookup (DNS, the system's own timeout) and a server that keeps sending a
# byte just under every 10 s.
#
# ROW_BUDGET (deadline 35 s → 45 s) — the tagger's row pipeline (tagger/nodes/extract_pdf.py): a
#   download must end, done or failed, well inside the row deadline (PER_ROW_DEADLINE_S, 90 s by
#   default). The tagger gives up a row at its deadline but cannot stop the worker thread, and the
#   process waits for that thread before it exits. 45 s is half the row deadline. A file must come
#   down within 35 s: 80 MB needs about 18 Mbit/s. The default of local_pdf.
# PATIENT_BUDGET (deadline 300 s → 310 s) — the web app (report PDF, review PDF·preview·pages,
#   analysis) and tag requeue's first-page check: no row deadline above them, and a large PDF on a
#   slow but healthy link must still come down (80 MB in 300 s: about 2.1 Mbit/s). The web runs it in
#   a worker thread, never on the event loop.
CACHE = "cache"
CACHE_CONNECT_TIMEOUT_S = 5
CACHE_READ_TIMEOUT_S = 10
CACHE_MAX_RETRIES = 1


@dataclass(frozen=True)
class DownloadBudget:
    """How long one ``local_pdf`` download may take, done or failed (see the comment at CACHE).
    The CACHE client's socket waits and tries are the same for every budget."""
    name: str
    deadline_s: int     # no body piece is read once this has passed since the download started


ROW_BUDGET = DownloadBudget("row", 35)
PATIENT_BUDGET = DownloadBudget("patient", 300)
#
# PROBE — check_bucket (the doctor command): one try, connect 5 s, each socket wait 5 s, so a
# blocked network is a quick answer (about 10 s at most, name lookup aside).
PROBE = "probe"
PROBE_CONNECT_TIMEOUT_S = 5
PROBE_READ_TIMEOUT_S = 5
PROBE_MAX_RETRIES = 0
_MAX_BACKOFF_S = 20              # botocore standard mode: the cap of one wait
_RETRY_AFTER_EXTRA_S = 5          # botocore standard mode: the most x-amz-retry-after adds
CHUNK_BYTES = 1024 * 1024         # reading a local file for its md5
PIECE_BYTES = 64 * 1024           # one read of a download body
_QUIET_LOGGERS = ("boto3", "botocore", "urllib3", "s3transfer")
_clock = time.monotonic           # tests move it

# Windows refuses ``os.replace`` while another process holds the target open without letting it
# be deleted (an antivirus scan, the indexer, a PDF viewer): tried this many times, waiting
# REPLACE_WAITS_S between tries (0.75 s in all), before the download counts as failed.
REPLACE_TRIES = 5
REPLACE_WAITS_S = (0.05, 0.1, 0.2, 0.4)
_sleep = time.sleep               # tests record it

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
TOO_SLOW = "받기가 {seconds}초 안에 끝나지 않았습니다"
STORED_DIFFERS = "보관소가 돌려준 ETag가 올린 파일의 md5와 다릅니다"
NO_ETAG = "보관소가 ETag를 돌려주지 않아 받은 내용을 확인할 수 없습니다"

_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_REGION_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
# Only the store's own answer means "no such object". A 404 without it — an empty or plain-text
# body, which botocore turns into the code "404", or "NotFound" — comes from a proxy or a wrong
# host, and reading it as "missing" would send a healthy report to review.
_MISSING_CODES = ("NoSuchKey",)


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
    ``s3`` and a value is missing or malformed, or boto3 / botocore is not installed
    (``BOTO3_MISSING``: found with ``find_spec``, which imports nothing, so every command's
    start-up check sees it before it does anything). Values are read with surrounding spaces
    removed; empty ``STORAGE_S3_REGION`` / ``STORAGE_S3_PREFIX`` mean their defaults (``auto``,
    ``pdf/``). Read at every call: nothing is kept between calls.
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
    remote = RemoteSettings(
        endpoint=_check_endpoint(values["STORAGE_S3_ENDPOINT"]),
        bucket=bucket,
        access_key_id=values["STORAGE_S3_ACCESS_KEY_ID"],
        secret_access_key=values["STORAGE_S3_SECRET_ACCESS_KEY"],
        region=region,
        prefix=_check_prefix(_value("STORAGE_S3_PREFIX") or DEFAULT_PREFIX),
    )
    if not _boto3_installed():
        raise StorageConfigError(BOTO3_MISSING)
    return remote


def _boto3_installed() -> bool:
    """Whether boto3 and botocore can be imported, found without importing them."""
    return all(find_spec(name) is not None for name in ("boto3", "botocore"))


def _check_endpoint(raw: str) -> str:
    """``scheme://host[:port]`` in lower case (a host name has no case, and the masking matches the
    host as written): https, or http only for 127.0.0.1 / localhost."""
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
    return f"{scheme}://{parts.netloc.lower()}"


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

    relative = _relative_text(relative)
    root = _resolved(settings.storage_base_dir())
    path = _resolved(root / relative)
    if not path.is_relative_to(root) or path.suffix.lower() != ".pdf":
        raise pdf.PDFNotFound(pdf.NOT_IN_STORAGE)
    written = Path(os.path.abspath(root / relative))
    inside = written if written.is_relative_to(root) and written != root else path
    return path, inside.relative_to(root).as_posix()


def _relative_text(relative: StrPath) -> str:
    """``relative`` with every ``\\`` turned into ``/``: Windows reads a backslash as a folder
    separator and Linux as part of a name, so without this the same ``file_path`` would name two
    different objects on the two systems."""
    return os.fspath(relative).replace("\\", "/")


_LONG_PREFIX = "\\\\?\\"
_LONG_UNC_PREFIX = "\\\\?\\UNC\\"


def _resolved(path: Path) -> Path:
    """``path.resolve()`` without the long-path prefix (``\\\\?\\``) that Windows' ``realpath``
    leaves on when a folder on the way is created while it resolves — another thread downloading
    into the same new month folder. With it, a file inside the storage folder looked outside it
    (NOT_IN_STORAGE) and the tagger called a healthy report unreadable. A path given with the
    prefix keeps it, as ``realpath`` does."""
    resolved = path.resolve()
    text = str(resolved)
    if not text.startswith(_LONG_PREFIX) or str(path).startswith(_LONG_PREFIX):
        return resolved
    if text.startswith(_LONG_UNC_PREFIX):
        return Path("\\\\" + text[len(_LONG_UNC_PREFIX):])
    return Path(text[len(_LONG_PREFIX):])


def object_name(relative: StrPath) -> str:
    """The name of ``relative`` (a DB ``file_path``) under the prefix; PDFNotFound(NOT_IN_STORAGE)
    when it fails the confinement."""
    return _locate(relative)[1]


def local_pdf(relative: StrPath, *, budget: DownloadBudget = ROW_BUDGET) -> Path:
    """The local path of the PDF at ``relative`` under STORAGE_BASE_DIR; downloaded first when the
    remote store is on and the file is not in the folder yet.

    ``budget``: how long that download may take — ROW_BUDGET (the default: the tagger's row
    pipeline) or PATIENT_BUDGET (the web app, tag requeue); see the comment at CACHE.

    PDFNotFound(NOT_IN_STORAGE): outside the folder or not ``.pdf``. PDFNotFound(FILE_MISSING): not
    in the folder (or a folder of that name) and, with the remote on, not in the bucket either.
    StorageConfigError: a wrong remote setting (checked first, even for a file in the folder).
    StorageUnavailable: the bucket could not be read, or the download did not end within the
    budget's deadline (the CACHE client: see cache_download_bound_s). Two threads asking for the
    same missing file download it once: the second waits, then finds the file.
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
        _fetch(remote, name, path, purpose=CACHE, deadline_s=budget.deadline_s)
    return path


def cache_download_bound_s(budget: DownloadBudget = ROW_BUDGET) -> float:
    """The longest a ``local_pdf`` download with ``budget`` can take, done or failed, with no byte
    arriving: the arithmetic in the comment at CACHE above."""
    tries = CACHE_MAX_RETRIES + 1
    waits = sum(min(2 ** number, _MAX_BACKOFF_S) + _RETRY_AFTER_EXTRA_S
                for number in range(CACHE_MAX_RETRIES))
    headers = tries * (CACHE_CONNECT_TIMEOUT_S + CACHE_READ_TIMEOUT_S) + waits
    return max(headers, budget.deadline_s + CACHE_READ_TIMEOUT_S)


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


def _build_client(remote: RemoteSettings, purpose: str):
    """A boto3 S3 client for ``remote`` (boto3 is imported here, on first use): the BULK, CACHE or
    PROBE timeouts and retries (see the comments at BULK, CACHE and PROBE)."""
    import boto3
    from botocore.config import Config

    for name in _QUIET_LOGGERS:   # not even with -v: their DEBUG lines carry headers and URLs
        logging.getLogger(name).setLevel(logging.WARNING)
    if purpose == CACHE:
        connect, read, retries = CACHE_CONNECT_TIMEOUT_S, CACHE_READ_TIMEOUT_S, CACHE_MAX_RETRIES
    elif purpose == PROBE:
        connect, read, retries = PROBE_CONNECT_TIMEOUT_S, PROBE_READ_TIMEOUT_S, PROBE_MAX_RETRIES
    else:
        connect, read, retries = CONNECT_TIMEOUT_S, READ_TIMEOUT_S, MAX_RETRIES
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        # botocore ≥ 1.36 adds CRC32 checksums to every PUT and validates them on GET by default;
        # S3-compatible stores differ there. Only when an operation requires it; the integrity
        # check is our own Content-MD5 on PUT and md5 = ETag after GET.
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        connect_timeout=connect,
        read_timeout=read,
        retries={"max_attempts": retries, "mode": "standard"},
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


def _client(remote: RemoteSettings, purpose: str = BULK):
    """One client per settings and purpose for the whole process (boto3 clients are thread-safe)."""
    key = (remote.endpoint, remote.region, remote.access_key_id, remote.secret_access_key, purpose)
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            try:
                client = _build_client(remote, purpose)
            except ImportError:
                raise StorageConfigError(BOTO3_MISSING) from None
            except Exception as exc:
                raise _unavailable(remote, "client", exc) from None
            _CLIENTS[key] = client
    return client


def _mask(text: str, remote: RemoteSettings) -> str:
    """``text`` with the access keys and the endpoint (and its host, in any letter case: some
    messages write the host as typed, others in lower case) replaced by ***."""
    host = urlsplit(remote.endpoint).hostname or ""
    for secret in (remote.secret_access_key, remote.access_key_id):
        if secret:
            text = text.replace(secret, "***")
    for address in (remote.endpoint, host):
        if address:
            text = re.sub(re.escape(address), "***", text, flags=re.IGNORECASE)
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
    """A missing object: the store's ``NoSuchKey`` only (not a missing bucket, which is a setting
    problem, and not a bare 404 from something in between)."""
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
    """Download ``<prefix><name>`` to ``target`` (same checks as the cache; the BULK client, no
    deadline: ``pdfs verify --sample`` takes the largest object too); its size.

    PDFNotFound(FILE_MISSING) when there is no such object. StorageConfigError when the remote is
    off.
    """
    remote = _required_remote()
    target = Path(target)
    return _fetch(remote, name, target, purpose=BULK)


def _fetch(remote: RemoteSettings, name: str, target: Path, *, purpose: str,
           deadline_s: Optional[float] = None) -> int:
    """Download into a temporary ``~<12 hex>.part`` beside ``target``, then ``os.replace``.

    The size must be the object's ContentLength and, for a single-PUT object, the md5 its ETag.
    Any failure removes the temporary file and leaves ``target`` as it was. ``os.replace``
    refused (Windows: another process holds ``target``) is tried REPLACE_TRIES times; still
    refused, a cache file (CACHE) already there with exactly the downloaded bytes (size and md5)
    is kept — another reader finished the same object first. ``download_to`` (BULK) never keeps a
    file it did not write. ``purpose``: the client; ``deadline_s``: the whole download's deadline
    (None: none — BULK).
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f"~{secrets.token_hex(6)}.part"
    try:
        size, md5_hex = _download(remote, name, temp, purpose, deadline_s)
        try:
            _replace(temp, target)
        except PermissionError:
            if not (purpose == CACHE and _same_file(target, size, md5_hex)):
                raise
        logger.debug("downloaded from the remote store: %s (%d bytes)", name, size)
        return size
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            logger.warning("could not remove a temporary download file: %s", temp.name)


def _replace(source: Path, target: Path) -> None:
    """``os.replace``, tried again after a short wait while Windows refuses it."""
    for wait in (*REPLACE_WAITS_S[:REPLACE_TRIES - 1], None):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if wait is None:
                raise
        _sleep(wait)


def _same_file(path: Path, size: int, md5_hex: str) -> bool:
    """Whether ``path`` is a file of exactly ``size`` bytes with md5 ``md5_hex`` (False when it
    cannot be read)."""
    try:
        return path.is_file() and path.stat().st_size == size and file_md5(path).hex() == md5_hex
    except OSError:
        return False


def _download(remote: RemoteSettings, name: str, temp: Path, purpose: str,
              deadline: Optional[float]) -> tuple[int, str]:
    """Write the object to ``temp``: (its size, its md5 in hex), checked against the response;
    StorageUnavailable(TOO_SLOW) once ``deadline`` seconds (None: no deadline) have passed."""
    from research_desk.core import pdf

    started = _clock()
    client = _client(remote, purpose)
    try:
        response = client.get_object(Bucket=remote.bucket, Key=remote.prefix + name)
    except Exception as exc:
        if _is_missing(exc):
            raise pdf.PDFNotFound(pdf.FILE_MISSING) from None
        raise _unavailable(remote, "get_object", exc) from None
    expected = response.get("ContentLength")
    etag = _clean_etag(response.get("ETag"))
    body = response["Body"]
    if not etag:                    # nothing to check the bytes against: keep none of them
        _close(body)
        raise _unavailable(remote, "get_object", reason=NO_ETAG)
    digest = hashlib.md5()
    size = 0
    try:
        chunks = body.iter_chunks(PIECE_BYTES)
        with open(temp, "xb") as out:
            while True:
                if deadline is not None and _clock() - started > deadline:
                    raise _unavailable(remote, "get_object",
                                       reason=TOO_SLOW.format(seconds=deadline))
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
    return size, digest.hexdigest()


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


def check_bucket() -> None:
    """One ``head_bucket`` of the configured bucket with the PROBE client (one try, 5 s waits):
    returns when the store answers that the bucket is there (an empty bucket too). Reads, lists and
    writes no object.

    StorageConfigError when the remote is off or a setting is wrong; StorageUnavailable (the
    operation and the error code only) when there is no such answer — a refused key, a missing
    bucket, no connection.
    """
    remote = _required_remote()
    client = _client(remote, PROBE)
    try:
        client.head_bucket(Bucket=remote.bucket)
    except Exception as exc:
        raise _unavailable(remote, "head_bucket", exc) from None
