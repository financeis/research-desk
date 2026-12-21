"""core.pdfstore: the remote PDF store (S3-compatible) with STORAGE_BASE_DIR as its cache.

No test reaches a bucket. Most use the in-memory client of ``fake_s3.py`` in place of
``pdfstore._build_client``; the "wire" tests make a real boto3 client whose requests are answered
by a botocore ``before-send`` handler, so the real request shape (URL, headers) and the real
listing decoding are checked without a network.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import pytest
from botocore.awsrequest import AWSResponse
from botocore.exceptions import EndpointConnectionError, ResponseStreamingError

from research_desk.core import pdf, pdfstore
from research_desk.core.pdf import FILE_MISSING, NOT_IN_STORAGE, PDFNotFound, resolve_in_storage
from research_desk.core.pdfstore import RemoteSettings, StorageConfigError, StorageUnavailable
from research_desk.core.tests.fake_s3 import FakeS3, client_error, md5_hex, without_boto3

# The real client maker, kept before the shared test setup swaps it for a refusal.
REAL_BUILD_CLIENT = pdfstore._build_client

ACCOUNT = "f00dfeedcafe0123456789abcdef0123"
ENDPOINT = f"https://{ACCOUNT}.r2.cloudflarestorage.com"
ACCESS_KEY = "AKIA-ACCESS-KEY-ID-0001"
SECRET_KEY = "secret-access-key-do-not-print-0002"
BUCKET = "research-pdfs"
SECRETS = (ACCOUNT, ENDPOINT, ACCESS_KEY, SECRET_KEY)

NFD_NAME = "7_" + unicodedata.normalize("NFD", "한글리포트") + ".pdf"
TRICKY_NAMES = [
    "1_a+b.pdf",
    "2_수익률 100%.pdf",
    "3_R&D.pdf",
    "4_#1 리포트.pdf",
    "5_two  spaces .pdf",
    "6_［삼성전자］＆반도체.pdf",
    NFD_NAME,
    "8_a+b %25 & # ［］.pdf",
]


def _assert_no_secrets(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text


@pytest.fixture
def storage(monkeypatch, tmp_path):
    """STORAGE_BASE_DIR in a temp folder (not created yet); the remote store off."""
    root = tmp_path / "reports"
    monkeypatch.setenv("STORAGE_BASE_DIR", str(root))
    return root


def _remote_env(monkeypatch, **overrides):
    values = {"STORAGE_REMOTE": "s3", "STORAGE_S3_ENDPOINT": ENDPOINT, "STORAGE_S3_BUCKET": BUCKET,
              "STORAGE_S3_ACCESS_KEY_ID": ACCESS_KEY, "STORAGE_S3_SECRET_ACCESS_KEY": SECRET_KEY}
    values.update(overrides)
    for name, value in values.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


@pytest.fixture
def s3(monkeypatch, storage):
    """The remote store on, answered by an in-memory client; ``s3.built`` lists the purpose of
    each client made."""
    fake = FakeS3(bucket=BUCKET)
    fake.built = []
    _remote_env(monkeypatch)

    def build(remote, purpose):
        fake.built.append(purpose)
        return fake

    monkeypatch.setattr(pdfstore, "_build_client", build)
    return fake


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.rglob("*") if p.name.endswith(".part"))


# ── off: exactly the local rule ──────────────────────────────────────────────

def _outcome(call):
    try:
        return ("path", call())
    except PDFNotFound as exc:
        return ("error", exc.message)


@pytest.mark.parametrize("relative", [
    "good.pdf", "2026/05/sub.PDF", "missing.pdf", "folder.pdf", "../outside.pdf", "note.txt",
    "../reports/good.pdf", "2026/../good.pdf", "C:good.pdf", "good.pdf:x.pdf",
])
def test_off_local_pdf_is_resolve_in_storage(storage, relative):
    _write(storage / "good.pdf", b"%PDF-1.4 good")
    _write(storage / "2026" / "05" / "sub.PDF", b"%PDF-1.4 sub")
    (storage / "folder.pdf").mkdir()
    _write(storage / "note.txt", b"text")
    _write(storage.parent / "outside.pdf", b"%PDF-1.4 outside")

    assert _outcome(lambda: pdfstore.local_pdf(relative)) == \
        _outcome(lambda: resolve_in_storage(storage, relative))


def test_off_absolute_paths_follow_the_same_rule(storage, tmp_path):
    inside = _write(storage / "abs.pdf", b"%PDF")
    outside = _write(tmp_path / "elsewhere.pdf", b"%PDF")
    assert pdfstore.local_pdf(str(inside)) == inside.resolve()
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.local_pdf(str(outside))
    assert exc.value.message == NOT_IN_STORAGE


def test_off_the_two_sentences_are_unchanged(storage):
    with pytest.raises(PDFNotFound) as missing:
        pdfstore.local_pdf("missing.pdf")
    with pytest.raises(PDFNotFound) as outside:
        pdfstore.local_pdf("../x.pdf")
    assert str(missing.value) == "로컬 PDF 파일이 없습니다. 수집 상태를 확인해 주세요."
    assert str(outside.value) == "PDF를 찾을 수 없습니다."


def test_off_nothing_is_uploaded_and_no_client_is_made(storage, monkeypatch):
    made = []
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: made.append(remote))
    path = _write(storage / "a.pdf", b"%PDF")
    pdfstore.upload_pdf("a.pdf", path)
    with pytest.raises(PDFNotFound):
        pdfstore.local_pdf("missing.pdf")
    assert made == []
    assert pdfstore.remote_settings() is None


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_switch_is_off(storage, monkeypatch, value):
    monkeypatch.setenv("STORAGE_REMOTE", value)
    assert pdfstore.remote_settings() is None


def test_off_commands_that_need_the_bucket_say_so(storage):
    for call in (pdfstore.remote_listing, lambda: pdfstore.put_file("a.pdf", "a.pdf"),
                 lambda: pdfstore.download_to("a.pdf", "x.pdf")):
        with pytest.raises(StorageConfigError) as exc:
            call()
        assert exc.value.detail == pdfstore.REMOTE_OFF


# ── settings ─────────────────────────────────────────────────────────────────

def test_settings_when_on(monkeypatch, storage):
    _remote_env(monkeypatch, STORAGE_REMOTE=" S3 ")
    remote = pdfstore.remote_settings()
    assert remote.endpoint == ENDPOINT
    assert remote.bucket == BUCKET
    assert remote.access_key_id == ACCESS_KEY
    assert remote.secret_access_key == SECRET_KEY
    assert remote.region == "auto"
    assert remote.prefix == "pdf/"
    _assert_no_secrets(repr(remote))


@pytest.mark.parametrize("raw,prefix", [
    (None, "pdf/"), ("", "pdf/"), ("  ", "pdf/"), ("pdfs", "pdfs/"), ("/archive/pdf/", "archive/pdf/"),
    ("pdf//", "pdf/"),
])
def test_prefix_is_one_folder_with_one_slash(monkeypatch, storage, raw, prefix):
    _remote_env(monkeypatch, STORAGE_S3_PREFIX=raw)
    assert pdfstore.remote_settings().prefix == prefix


@pytest.mark.parametrize("raw", ["/", "//", "a//b", "../pdf", "a/./b", "a\\b"])
def test_a_prefix_that_is_no_folder_is_refused(monkeypatch, storage, raw):
    _remote_env(monkeypatch, STORAGE_S3_PREFIX=raw)
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.PREFIX_INVALID


@pytest.mark.parametrize("raw,region", [(None, "auto"), ("", "auto"), ("us-east-1", "us-east-1")])
def test_region_defaults_to_auto(monkeypatch, storage, raw, region):
    _remote_env(monkeypatch, STORAGE_S3_REGION=raw)
    assert pdfstore.remote_settings().region == region


def test_an_unknown_switch_value_is_refused(monkeypatch, storage):
    _remote_env(monkeypatch, STORAGE_REMOTE="r2")
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert str(exc.value) == "PDF 보관소 설정 오류: STORAGE_REMOTE는 비워 두거나 s3여야 합니다"


@pytest.mark.parametrize("name", pdfstore.REQUIRED_WHEN_ON)
@pytest.mark.parametrize("value", [None, "", "  "])
def test_each_required_value_is_named_when_missing(monkeypatch, storage, name, value):
    _remote_env(monkeypatch, **{name: value})
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.REQUIRED_MISSING.format(name=name)
    assert name in str(exc.value)


@pytest.mark.parametrize("endpoint,expected", [
    (ENDPOINT, ENDPOINT),
    (ENDPOINT + "/", ENDPOINT),
    ("https://s3.example.com:8443", "https://s3.example.com:8443"),
    ("http://127.0.0.1:9000", "http://127.0.0.1:9000"),
    ("http://localhost:9000/", "http://localhost:9000"),
    ("HTTPS://store.example.com", "https://store.example.com"),
    ("https://Store.EXAMPLE.com:8443/", "https://store.example.com:8443"),   # a host has no case
    ("HTTP://LocalHost:9000", "http://localhost:9000"),
])
def test_endpoints_that_are_allowed(monkeypatch, storage, endpoint, expected):
    _remote_env(monkeypatch, STORAGE_S3_ENDPOINT=endpoint)
    assert pdfstore.remote_settings().endpoint == expected


@pytest.mark.parametrize("endpoint", [
    f"http://{ACCOUNT}.r2.cloudflarestorage.com",              # http off this PC
    "http://192.168.0.10:9000",
    f"https://{ACCOUNT}.r2.cloudflarestorage.com/{BUCKET}",    # a path (the bucket) in the address
    f"https://{ACCESS_KEY}:{SECRET_KEY}@store.example.com",     # user info
    "https://store.example.com?x=1",
    "ftp://store.example.com",
    f"{ACCOUNT}.r2.cloudflarestorage.com",                      # no scheme
    "https://store.example.com:port",
    "https://",
])
def test_endpoints_that_are_refused_without_echoing_them(monkeypatch, storage, endpoint):
    _remote_env(monkeypatch, STORAGE_S3_ENDPOINT=endpoint)
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.ENDPOINT_INVALID
    _assert_no_secrets(str(exc.value))


@pytest.mark.parametrize("bucket", ["ab", "Research-PDFs", "research_pdfs", "-pdfs", "pdfs-", "a" * 64])
def test_bucket_names_follow_the_store_rules(monkeypatch, storage, bucket):
    _remote_env(monkeypatch, STORAGE_S3_BUCKET=bucket)
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.BUCKET_INVALID


def test_region_must_be_a_plain_name(monkeypatch, storage):
    _remote_env(monkeypatch, STORAGE_S3_REGION="auto; drop")
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.REGION_INVALID


def test_settings_are_read_at_every_call(monkeypatch, storage):
    assert pdfstore.remote_settings() is None
    _remote_env(monkeypatch)
    assert pdfstore.remote_settings().bucket == BUCKET
    monkeypatch.setenv("STORAGE_S3_BUCKET", "other-bucket")
    assert pdfstore.remote_settings().bucket == "other-bucket"


def test_a_wrong_setting_stops_even_a_cached_file(monkeypatch, s3, storage):
    _write(storage / "cached.pdf", b"%PDF")
    monkeypatch.setenv("STORAGE_REMOTE", "minio")
    with pytest.raises(StorageConfigError):
        pdfstore.local_pdf("cached.pdf")


def test_without_boto3_the_store_is_not_ready(monkeypatch, s3):
    def no_boto3(remote, purpose):
        raise ImportError("No module named 'boto3'")

    monkeypatch.setattr(pdfstore, "_build_client", no_boto3)
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_listing()
    assert exc.value.detail == pdfstore.BOTO3_MISSING


def test_without_boto3_a_store_that_is_on_is_a_wrong_setting_before_any_call(monkeypatch, s3,
                                                                            storage):
    without_boto3(monkeypatch)
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.remote_settings()
    assert exc.value.detail == pdfstore.BOTO3_MISSING
    assert str(exc.value) == ("PDF 보관소 설정 오류: boto3가 설치되어 있지 않습니다"
                              "(pip install -r requirements.txt)")
    _write(storage / "cached.pdf", b"%PDF")
    for call in (lambda: pdfstore.local_pdf("cached.pdf"), pdfstore.remote_listing,
                 lambda: pdfstore.upload_pdf("cached.pdf", storage / "cached.pdf")):
        with pytest.raises(StorageConfigError):
            call()
    assert s3.built == [] and s3.calls == []


def test_without_boto3_a_store_that_is_off_is_fine(monkeypatch, storage):
    without_boto3(monkeypatch)
    assert pdfstore.remote_settings() is None
    _write(storage / "a.pdf", b"%PDF")
    assert pdfstore.local_pdf("a.pdf") == (storage / "a.pdf").resolve()


def test_the_settings_check_imports_no_boto3(tmp_path):
    """``find_spec`` finds boto3 without importing it: a command checks its settings and still
    has not loaded boto3 or botocore."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "STORAGE_REMOTE": "s3", "STORAGE_S3_ENDPOINT": ENDPOINT,
           "STORAGE_S3_BUCKET": BUCKET, "STORAGE_S3_ACCESS_KEY_ID": ACCESS_KEY,
           "STORAGE_S3_SECRET_ACCESS_KEY": SECRET_KEY}
    code = ("import sys\n"
            "from research_desk.core import pdfstore\n"
            "assert pdfstore.remote_settings().bucket == 'research-pdfs'\n"
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('boto3', 'botocore')))\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[3],
                          env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


# ── object names ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("relative,name", [
    ("123_report.pdf", "123_report.pdf"),
    ("2026/05/123_report.PDF", "2026/05/123_report.PDF"),
    ("2026\\05\\x.pdf", "2026/05/x.pdf"),
    ("2026/../a.pdf", "a.pdf"),
    (NFD_NAME, NFD_NAME),
])
def test_object_names_are_the_path_under_the_folder(storage, relative, name):
    assert pdfstore.object_name(relative) == name


def test_object_names_keep_the_letter_case_as_written(storage):
    # On a case-insensitive disk the file found may be spelled otherwise; the key must not follow
    # it, or the same DB row would give another key on a PC without the file.
    _write(storage / "lower.pdf", b"%PDF")
    assert pdfstore.object_name("LOWER.pdf") == "LOWER.pdf"


def test_object_names_never_change_unicode_form(storage):
    name = pdfstore.object_name(NFD_NAME)
    assert unicodedata.is_normalized("NFD", name)
    assert name != unicodedata.normalize("NFC", name)


@pytest.mark.parametrize("relative", ["../x.pdf", "x.txt", "folder/../../x.pdf", "x.pdf.part",
                                      "C:x.pdf", "x.pdf:y.pdf", "2026\\a:b.pdf"])
def test_object_names_are_confined(storage, relative):
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.object_name(relative)
    assert exc.value.message == NOT_IN_STORAGE


# ── upload ───────────────────────────────────────────────────────────────────

def test_upload_is_one_put_object_with_the_md5_of_the_bytes(s3, storage):
    data = b"%PDF-1.7 " + bytes(range(256)) * 50
    path = _write(storage / "123_report.pdf", data)

    pdfstore.upload_pdf("123_report.pdf", path)

    assert [name for name, _ in s3.calls] == ["put_object"]
    (_, call), = s3.calls
    assert call["Bucket"] == BUCKET
    assert call["Key"] == "pdf/123_report.pdf"
    assert call["ContentLength"] == len(data)
    # base64 of the raw 16-byte digest — not of the hex text
    assert call["ContentMD5"] == base64.b64encode(hashlib.md5(data).digest()).decode("ascii")
    assert len(base64.b64decode(call["ContentMD5"])) == 16
    assert call["Body"] is not bytes and issubclass(call["Body"], io.IOBase)   # a file handle
    assert s3.objects["pdf/123_report.pdf"] == data


def test_upload_with_another_prefix(monkeypatch, s3, storage):
    monkeypatch.setenv("STORAGE_S3_PREFIX", "/archive/")
    path = _write(storage / "a.pdf", b"%PDF")
    pdfstore.upload_pdf("a.pdf", path)
    assert list(s3.objects) == ["archive/a.pdf"]


def test_a_stored_etag_that_is_not_the_md5_fails_the_upload(s3, storage):
    s3.put_etag = "0123456789abcdef0123456789abcdef-1"
    path = _write(storage / "a.pdf", b"%PDF")
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.upload_pdf("a.pdf", path)
    assert pdfstore.STORED_DIFFERS in str(exc.value)


def test_put_file_uses_a_digest_already_computed(s3, storage):
    data = b"%PDF-1.4 x"
    path = _write(storage / "a.pdf", data)
    etag = pdfstore.put_file("a.pdf", path, md5=hashlib.md5(data).digest())
    assert etag == md5_hex(data)
    with pytest.raises(StorageUnavailable) as exc:   # a wrong digest is refused by the store
        pdfstore.put_file("a.pdf", path, md5=hashlib.md5(b"other").digest())
    assert "BadDigest" in str(exc.value)


def test_upload_refuses_names_outside_the_folder(s3, storage, tmp_path):
    path = _write(tmp_path / "outside.pdf", b"%PDF")
    with pytest.raises(PDFNotFound):
        pdfstore.upload_pdf("../outside.pdf", path)
    assert s3.calls == []


# ── the tricky names go round unchanged ──────────────────────────────────────

def test_tricky_names_survive_upload_listing_and_download(s3, storage):
    contents = {}
    for number, name in enumerate(TRICKY_NAMES):
        contents[name] = b"%PDF-1.4 " + name.encode("utf-8") + bytes([number]) * 100
        pdfstore.upload_pdf(name, _write(storage / name, contents[name]))

    assert set(s3.objects) == {"pdf/" + name for name in TRICKY_NAMES}
    listing = pdfstore.remote_listing()
    assert set(listing) == set(TRICKY_NAMES)
    for name in TRICKY_NAMES:
        assert listing[name] == (len(contents[name]), md5_hex(contents[name]))
    assert unicodedata.is_normalized("NFD", next(n for n in listing if n.startswith("7_")))

    for name in TRICKY_NAMES:
        (storage / name).unlink()
        path = pdfstore.local_pdf(name)
        assert path == (storage / name).resolve()
        assert path.read_bytes() == contents[name]
    assert [call["Key"] for op, call in s3.calls if op == "get_object"] == \
        ["pdf/" + name for name in TRICKY_NAMES]


# ── listing ──────────────────────────────────────────────────────────────────

def test_listing_follows_short_truncated_pages_and_never_asks_for_encoded_keys(s3):
    for number in range(5):
        s3.store(f"pdf/{number}.pdf", b"x" * number)
    s3.store("other/elsewhere.pdf", b"not under the prefix")
    s3.store("pdf/", b"")      # a folder marker some tools make

    seen = []
    listing = pdfstore.remote_listing(progress=seen.append)

    assert sorted(listing) == [f"{number}.pdf" for number in range(5)]
    lists = [call for op, call in s3.calls if op == "list_objects_v2"]
    assert len(lists) == 3                                   # 2 + 2 + 2 keys, fewer than MaxKeys
    # each next page asked with the opaque token the store handed out, exactly as given
    assert [call["ContinuationToken"] for call in lists] == [None, *s3._tokens]
    assert list(s3._tokens.values()) == [2, 4]
    assert all(call["Prefix"] == "pdf/" for call in lists)
    assert seen == [1, 3, 5]                                 # the marker "pdf/" is not a file


def test_listing_cleans_etags(s3):
    s3.store("pdf/a.pdf", b"a", etag="ABCDEF0123456789ABCDEF0123456789")
    s3.store("pdf/b.pdf", b"bb", etag="0123456789abcdef0123456789abcdef-3")
    assert pdfstore.remote_listing() == {
        "a.pdf": (1, "abcdef0123456789abcdef0123456789"),
        "b.pdf": (2, "0123456789abcdef0123456789abcdef-3"),
    }


def test_a_listing_failure_is_unavailable(s3):
    s3.errors["list_objects_v2"] = client_error("AccessDenied", 403, "ListObjectsV2")
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.remote_listing()
    assert "AccessDenied" in str(exc.value) and "HTTP 403" in str(exc.value)


@pytest.mark.parametrize("etag,md5,matches", [
    ('"0123456789ABCDEF0123456789ABCDEF"', "0123456789abcdef0123456789abcdef", True),
    ("0123456789abcdef0123456789abcdef", "0123456789ABCDEF0123456789ABCDEF", True),
    ("0123456789abcdef0123456789abcdef-2", "0123456789abcdef0123456789abcdef", False),
    ("", "0123456789abcdef0123456789abcdef", False),
    ("ffff", "0123456789abcdef0123456789abcdef", False),
])
def test_etag_matches(etag, md5, matches):
    assert pdfstore.etag_matches(etag, md5) is matches


# ── download into the cache ──────────────────────────────────────────────────

def test_a_missing_file_is_downloaded_into_a_new_cache_folder(s3, storage):
    data = b"%PDF-1.7 remote"
    s3.store("pdf/2026/05/123_x.pdf", data)
    assert not storage.exists()

    path = pdfstore.local_pdf("2026/05/123_x.pdf")

    assert path == (storage / "2026" / "05" / "123_x.pdf").resolve()
    assert path.read_bytes() == data
    assert _leftovers(storage) == []


def test_a_cached_file_is_not_checked_again(s3, storage):
    _write(storage / "a.pdf", b"local copy")
    s3.store("pdf/a.pdf", b"another remote copy")
    assert pdfstore.local_pdf("a.pdf").read_bytes() == b"local copy"
    assert s3.calls == []


def test_missing_in_the_bucket_too_is_file_missing(s3, storage):
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.local_pdf("nowhere.pdf")
    assert exc.value.message == FILE_MISSING
    assert _leftovers(storage) == [] and not (storage / "nowhere.pdf").exists()


def test_a_folder_with_the_name_is_file_missing_without_asking_the_bucket(s3, storage):
    (storage / "folder.pdf").mkdir(parents=True)
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.local_pdf("folder.pdf")
    assert exc.value.message == FILE_MISSING
    assert s3.calls == []


def test_outside_the_folder_never_asks_the_bucket(s3, storage):
    for relative in ("../x.pdf", "x.txt"):
        with pytest.raises(PDFNotFound) as exc:
            pdfstore.local_pdf(relative)
        assert exc.value.message == NOT_IN_STORAGE
    assert s3.calls == []


@pytest.mark.parametrize("code,status", [("NoSuchBucket", 404), ("AccessDenied", 403),
                                         ("InternalError", 500), ("SlowDown", 503),
                                         # a 404 without the store's NoSuchKey: a proxy, a wrong
                                         # host — never "the report has no PDF"
                                         ("404", 404), ("NotFound", 404)])
def test_other_bucket_errors_are_unavailable_not_missing(s3, storage, code, status):
    s3.errors["get_object"] = client_error(code, status, "GetObject")
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("a.pdf")
    assert code in str(exc.value)
    assert not isinstance(exc.value, PDFNotFound)


def test_a_wrong_bucket_is_unavailable_not_missing(monkeypatch, s3, storage):
    monkeypatch.setenv("STORAGE_S3_BUCKET", "another-bucket")
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("a.pdf")
    assert "NoSuchBucket" in str(exc.value)


def test_a_short_download_leaves_nothing(s3, storage):
    s3.store("pdf/a.pdf", b"%PDF" + b"x" * 5000)
    s3.body_options = {"cut_at": 1000}
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("a.pdf")
    assert pdfstore.SHORT_DOWNLOAD in str(exc.value)
    assert not (storage / "a.pdf").exists()
    assert _leftovers(storage) == []


@pytest.mark.parametrize("error", [
    ResponseStreamingError(error="connection broken"),
    ConnectionResetError("reset"),
    TimeoutError("read timed out"),
])
def test_a_download_broken_in_the_middle_leaves_nothing(s3, storage, error):
    s3.store("pdf/a.pdf", b"%PDF" + b"x" * (3 * pdfstore.CHUNK_BYTES))
    s3.body_options = {"fail_at": pdfstore.CHUNK_BYTES, "fail_with": error}
    with pytest.raises(StorageUnavailable):
        pdfstore.local_pdf("a.pdf")
    assert not (storage / "a.pdf").exists()
    assert _leftovers(storage) == []


def test_a_download_whose_md5_is_not_the_etag_leaves_nothing(s3, storage):
    s3.store("pdf/a.pdf", b"%PDF corrupted on the way", etag=md5_hex(b"%PDF the stored bytes"))
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("a.pdf")
    assert pdfstore.CORRUPT_DOWNLOAD in str(exc.value)
    assert not (storage / "a.pdf").exists()
    assert _leftovers(storage) == []


def test_a_multipart_object_is_checked_by_size_only_on_download(s3, storage):
    data = b"%PDF multipart"
    s3.store("pdf/a.pdf", data, etag="f77dc0eecdebcd774a2a22cb393ad2ff-2")
    assert pdfstore.local_pdf("a.pdf").read_bytes() == data


def test_a_failed_write_leaves_no_temporary_file(s3, storage, monkeypatch):
    s3.store("pdf/a.pdf", b"%PDF" * 10)
    real_open = open

    class FullDisk(io.RawIOBase):
        def __init__(self, name, mode):
            self._file = real_open(name, mode)

        def write(self, data):
            raise OSError(28, "No space left on device")

        def close(self):
            self._file.close()
            super().close()

    monkeypatch.setattr("builtins.open", lambda name, mode="r", *a, **k:
                        FullDisk(name, mode) if str(name).endswith(".part") else real_open(name, mode, *a, **k))
    with pytest.raises(OSError):
        pdfstore.local_pdf("a.pdf")
    monkeypatch.undo()
    assert _leftovers(storage) == []
    assert not (storage / "a.pdf").exists()


def test_the_temporary_name_is_short_and_in_the_same_folder(s3, storage, monkeypatch):
    s3.store("pdf/sub/" + "긴이름" * 30 + ".pdf", b"%PDF")
    seen = []
    real_replace = pdfstore.os.replace

    def replace(source, target):
        seen.append((Path(source), Path(target)))
        real_replace(source, target)

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    pdfstore.local_pdf("sub/" + "긴이름" * 30 + ".pdf")
    (source, target), = seen
    assert source.parent == target.parent
    assert source.name.startswith("~") and source.name.endswith(".part")
    assert len(source.name) == len("~") + 12 + len(".part")


def test_a_refused_replace_keeps_a_complete_file_already_there(s3, storage, monkeypatch):
    data = b"%PDF same size"
    s3.store("pdf/a.pdf", data)

    def replace(source, target):
        Path(target).write_bytes(data)      # another process finished the same file first
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    assert pdfstore.local_pdf("a.pdf") == (storage / "a.pdf").resolve()
    assert (storage / "a.pdf").read_bytes() == data
    assert _leftovers(storage) == []


def test_a_refused_replace_without_a_good_file_fails(s3, storage, monkeypatch):
    s3.store("pdf/a.pdf", b"%PDF the full content")

    def replace(source, target):
        Path(target).write_bytes(b"%PDF")   # a different size: not the same file
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    with pytest.raises(PermissionError):
        pdfstore.local_pdf("a.pdf")
    assert _leftovers(storage) == []


@pytest.fixture
def naps(monkeypatch):
    """The waits between ``os.replace`` tries, recorded instead of slept."""
    slept = []
    monkeypatch.setattr(pdfstore, "_sleep", slept.append, raising=False)
    return slept


def test_a_refused_replace_is_tried_again_after_short_waits(s3, storage, monkeypatch, naps):
    """Windows refuses the swap while an antivirus scan or an indexer holds the file for a
    moment: the download is not thrown away for that."""
    s3.store("pdf/a.pdf", b"%PDF the full content")
    real_replace = pdfstore.os.replace
    tries = []

    def replace(source, target):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "Access is denied")
        real_replace(source, target)

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    assert pdfstore.local_pdf("a.pdf") == (storage / "a.pdf").resolve()
    assert (storage / "a.pdf").read_bytes() == b"%PDF the full content"
    assert len(tries) == 3 and len(naps) == 2 and all(0 < wait <= 0.5 for wait in naps)
    assert _leftovers(storage) == []


def test_a_replace_refused_every_time_gives_up_after_a_few_tries(s3, storage, monkeypatch, naps):
    s3.store("pdf/a.pdf", b"%PDF the full content")
    tries = []

    def replace(source, target):
        tries.append(1)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    with pytest.raises(PermissionError):
        pdfstore.local_pdf("a.pdf")
    assert len(tries) == pdfstore.REPLACE_TRIES and len(naps) == pdfstore.REPLACE_TRIES - 1
    assert sum(naps) < 1.0
    assert not (storage / "a.pdf").exists() and _leftovers(storage) == []


def test_a_refused_replace_never_keeps_a_file_of_the_same_size_but_other_content(s3, storage,
                                                                                monkeypatch, naps):
    data = b"%PDF the true content"
    s3.store("pdf/a.pdf", data)
    evil = b"%PDF the fake content"
    assert len(evil) == len(data)

    def replace(source, target):
        Path(target).write_bytes(evil)      # a file of the same size took the place
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    with pytest.raises(PermissionError):
        pdfstore.local_pdf("a.pdf")
    assert _leftovers(storage) == []


def test_download_to_never_keeps_a_file_it_did_not_write(s3, tmp_path, monkeypatch, naps):
    """A verify sample must be the bytes just downloaded: no "already there" shortcut."""
    data = b"%PDF sample"
    s3.store("pdf/a.pdf", data)
    target = tmp_path / "samples" / "one.pdf"
    target.parent.mkdir()
    target.write_bytes(data)

    def replace(source, target):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(pdfstore.os, "replace", replace)
    with pytest.raises(PermissionError):
        pdfstore.download_to("a.pdf", target)
    assert [p.name for p in target.parent.iterdir()] == ["one.pdf"]


def test_download_to_writes_a_given_place(s3, tmp_path):
    s3.store("pdf/a b+c.pdf", b"%PDF sample")
    target = tmp_path / "samples" / "one.pdf"
    assert pdfstore.download_to("a b+c.pdf", target) == len(b"%PDF sample")
    assert target.read_bytes() == b"%PDF sample"
    with pytest.raises(PDFNotFound):
        pdfstore.download_to("nowhere.pdf", tmp_path / "samples" / "two.pdf")


# ── a folder created while another thread resolves ──────────────────────────

def test_a_path_resolved_while_its_folder_is_being_made_is_still_inside(s3, storage, monkeypatch):
    """Windows' realpath keeps its long-path prefix (``\\\\?\\``) when a folder on the way appears
    while it resolves (another thread downloading into the same new month folder): the file then
    looked outside the storage folder (NOT_IN_STORAGE) and the tagger called a healthy report
    unreadable. The race, made certain here: every ``.pdf`` path resolves with the prefix."""
    import os

    s3.store("pdf/2026/05/a.pdf", b"%PDF a")
    real = os.path.realpath

    def racing(path, *args, **kwargs):
        text = real(path, *args, **kwargs)
        return "\\\\?\\" + text if str(path).endswith(".pdf") else text

    monkeypatch.setattr(os.path, "realpath", racing)
    assert pdfstore.local_pdf("2026/05/a.pdf") == storage / "2026" / "05" / "a.pdf"
    assert pdfstore.object_name("2026/05/a.pdf") == "2026/05/a.pdf"
    assert (storage / "2026" / "05" / "a.pdf").read_bytes() == b"%PDF a"
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.local_pdf("../outside.pdf")            # still confined
    assert exc.value.message == NOT_IN_STORAGE


def test_many_readers_filling_new_folders_at_once_all_find_their_files(s3, storage):
    """The real race: several threads download into folders that do not exist yet."""
    from concurrent.futures import ThreadPoolExecutor

    names = [f"r{round_}/05/{n}.pdf" for round_ in range(15) for n in range(4)]
    for name in names:
        s3.store("pdf/" + name, name.encode())
    with ThreadPoolExecutor(max_workers=4) as pool:
        found = list(pool.map(pdfstore.local_pdf, names))
    assert found == [storage / name for name in names]


# ── one download per file at a time ─────────────────────────────────────────

def _wait_until(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


def test_two_readers_of_one_cold_file_download_it_once(s3, storage):
    data = b"%PDF cold"
    s3.store("pdf/cold.pdf", data)
    release = threading.Event()
    s3.before_get = lambda key: release.wait(5)
    results, errors = [], []

    def read():
        try:
            results.append(pdfstore.local_pdf("cold.pdf"))
        except Exception as exc:   # pragma: no cover - reported below
            errors.append(exc)

    first = threading.Thread(target=read)
    first.start()
    _wait_until(lambda: s3.count("get_object") == 1)
    second = threading.Thread(target=read)
    second.start()
    key = next(iter(pdfstore._KEY_LOCKS))
    _wait_until(lambda: pdfstore._KEY_LOCKS[key][1] == 2)   # the second waits on the same lock
    release.set()
    first.join(5)
    second.join(5)

    assert errors == []
    assert results == [(storage / "cold.pdf").resolve()] * 2
    assert s3.count("get_object") == 1
    assert pdfstore._KEY_LOCKS == {}


def test_different_files_download_side_by_side(s3, storage):
    s3.store("pdf/slow.pdf", b"%PDF slow")
    s3.store("pdf/fast.pdf", b"%PDF fast")
    release = threading.Event()
    s3.before_get = lambda key: release.wait(5) if key.endswith("slow.pdf") else None
    slow = threading.Thread(target=pdfstore.local_pdf, args=("slow.pdf",))
    slow.start()
    _wait_until(lambda: s3.count("get_object") == 1)
    try:
        assert pdfstore.local_pdf("fast.pdf").read_bytes() == b"%PDF fast"   # not held up
    finally:
        release.set()
        slow.join(5)


def test_the_download_is_outside_the_pymupdf_lock(s3, storage):
    s3.store("pdf/a.pdf", b"%PDF")
    held = []
    s3.before_get = lambda key: held.append(pdf._PYMUPDF_LOCK._is_owned())
    pdfstore.local_pdf("a.pdf")
    assert held == [False]


# ── no secrets in errors or logs ─────────────────────────────────────────────

def test_errors_carry_no_keys_and_no_endpoint(s3, storage, caplog):
    caplog.set_level(logging.DEBUG)
    failures = [
        EndpointConnectionError(endpoint_url=f"{ENDPOINT}/{BUCKET}/pdf/a.pdf"),
        client_error(f"SignatureDoesNotMatch {ACCESS_KEY}", 403, "GetObject"),
        RuntimeError(f"weird failure for {SECRET_KEY} at {ENDPOINT}"),
    ]
    for failure in failures:
        s3.errors["get_object"] = failure
        with pytest.raises(StorageUnavailable) as exc:
            pdfstore.local_pdf("a.pdf")
        _assert_no_secrets(str(exc.value))
        assert exc.value.__cause__ is None and exc.value.__suppress_context__
    s3.errors.clear()
    s3.errors["put_object"] = failures[0]
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.upload_pdf("a.pdf", _write(storage / "a.pdf", b"%PDF"))
    _assert_no_secrets(str(exc.value))
    _assert_no_secrets(caplog.text)


def test_an_endpoint_written_in_capitals_is_masked_in_any_case(monkeypatch, s3):
    _remote_env(monkeypatch, STORAGE_S3_ENDPOINT=ENDPOINT.upper())
    remote = pdfstore.remote_settings()
    assert remote.endpoint == ENDPOINT
    upper_host = ENDPOINT.upper().split("//")[1]
    text = (f"Could not connect to the endpoint URL: {ENDPOINT.upper()}/x and "
            f"HTTPSConnectionPool(host='{upper_host}') / {upper_host.lower()} / {upper_host.title()}")
    masked = pdfstore._mask(text, remote)
    assert ACCOUNT.lower() not in masked.lower(), masked


def test_a_client_that_cannot_be_made_names_no_secret(monkeypatch, s3):
    def broken(remote, purpose):
        raise ValueError(f"Invalid endpoint: {remote.endpoint} for {remote.access_key_id}")

    monkeypatch.setattr(pdfstore, "_build_client", broken)
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.remote_listing()
    _assert_no_secrets(str(exc.value))


def test_one_client_per_settings_and_purpose(s3, storage):
    s3.store("pdf/a.pdf", b"%PDF")
    s3.store("pdf/b.pdf", b"%PDF")
    pdfstore.remote_listing()
    pdfstore.remote_listing()
    pdfstore.local_pdf("a.pdf")
    pdfstore.local_pdf("b.pdf")
    assert s3.built == [pdfstore.BULK, pdfstore.CACHE]


# ── the real client, answered without a network ──────────────────────────────

class _Raw(io.BytesIO):
    def stream(self, **kwargs):
        data = self.read()
        while data:
            yield data
            data = self.read()


def _wire_client(answer, purpose=pdfstore.BULK):
    remote = RemoteSettings(endpoint=ENDPOINT, bucket=BUCKET, access_key_id=ACCESS_KEY,
                            secret_access_key=SECRET_KEY, region="auto", prefix="pdf/")
    client = REAL_BUILD_CLIENT(remote, purpose)
    sent = []

    def before_send(request, **kwargs):
        sent.append(request)
        return answer(request)

    client.meta.events.register("before-send.s3", before_send)
    return client, sent


def test_the_real_client_is_set_up_for_s3_compatible_stores():
    client, _ = _wire_client(lambda request: None)
    config = client.meta.config
    assert client.meta.endpoint_url == ENDPOINT
    assert client.meta.region_name == "auto"
    assert config.signature_version == "s3v4"
    assert config.s3["addressing_style"] == "path"
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"
    # 5 retries after the first try (botocore keeps it as 6 attempts in all)
    assert config.retries == {"total_max_attempts": 6, "mode": "standard"}
    assert (config.connect_timeout, config.read_timeout) == (10, 60)
    assert config.max_pool_connections == pdfstore.MAX_POOL_CONNECTIONS
    for name in ("boto3", "botocore", "urllib3"):
        assert logging.getLogger(name).level == logging.WARNING


def test_the_real_put_sends_content_md5_and_no_other_checksum(monkeypatch, s3, storage):
    client, sent = _wire_client(lambda request: AWSResponse(
        request.url, 200, {"ETag": f'"{md5_hex(data)}"'}, _Raw(b"")))
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    data = b"%PDF-1.7 wire"
    pdfstore.upload_pdf("1_a+b ［삼성］.pdf", _write(storage / "1_a+b ［삼성］.pdf", data))

    (request,) = sent
    headers = {key.lower(): value for key, value in request.headers.items()}
    assert request.method == "PUT"
    # path style: <endpoint>/<bucket>/<key>, the key percent-encoded ("+" is %2B, space %20)
    assert request.url == f"{ENDPOINT}/{BUCKET}/pdf/" + quote("1_a+b ［삼성］.pdf", safe="")
    md5_header = headers["content-md5"]
    assert (md5_header.decode() if isinstance(md5_header, bytes) else md5_header) == \
        base64.b64encode(hashlib.md5(data).digest()).decode("ascii")
    assert not [key for key in headers if key.startswith("x-amz-checksum")]
    assert "x-amz-sdk-checksum-algorithm" not in headers
    assert b"aws-chunked" not in (headers.get("content-encoding") or b"")


def test_the_real_listing_decodes_the_keys_it_asked_to_be_encoded(monkeypatch, s3):
    def answer(request):
        assert "encoding-type=url" in request.url   # botocore asks for it on its own …
        items = "".join(
            f"<Contents><Key>{quote('pdf/' + name, safe='/')}</Key><Size>{number}</Size>"
            f"<ETag>&quot;ABCDEF0123456789ABCDEF012345678{number}&quot;</ETag></Contents>"
            for number, name in enumerate(TRICKY_NAMES))
        xml = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
               f"<Name>{BUCKET}</Name><Prefix>pdf%2F</Prefix><KeyCount>{len(TRICKY_NAMES)}</KeyCount>"
               "<MaxKeys>1000</MaxKeys><EncodingType>url</EncodingType><IsTruncated>false</IsTruncated>"
               f"{items}</ListBucketResult>")
        return AWSResponse(request.url, 200, {}, _Raw(xml.encode("utf-8")))

    client, sent = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    listing = pdfstore.remote_listing()

    assert set(listing) == set(TRICKY_NAMES)              # … and decodes them back
    assert listing["1_a+b.pdf"] == (0, "abcdef0123456789abcdef0123456780")
    assert unicodedata.is_normalized("NFD", next(n for n in listing if n.startswith("7_")))
    assert len(sent) == 1


def test_the_real_get_asks_for_the_exact_key(monkeypatch, s3, storage):
    data = b"%PDF-1.4 nfd"

    def answer(request):
        return AWSResponse(request.url, 200, {"Content-Length": str(len(data)),
                                              "ETag": f'"{md5_hex(data)}"'}, _Raw(data))

    client, sent = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    path = pdfstore.local_pdf(NFD_NAME)

    assert path.read_bytes() == data
    assert sent[0].url == f"{ENDPOINT}/{BUCKET}/pdf/" + quote(NFD_NAME, safe="")


# ── two clients: tight for the cache reads, generous for the pdfs commands ───

def test_the_real_cache_client_gives_up_quickly():
    client, _ = _wire_client(lambda request: None, purpose=pdfstore.CACHE)
    config = client.meta.config
    assert client.meta.endpoint_url == ENDPOINT
    assert config.signature_version == "s3v4"
    assert config.s3["addressing_style"] == "path"
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"
    assert (config.connect_timeout, config.read_timeout) == (5, 10)
    assert config.retries == {"total_max_attempts": 2, "mode": "standard"}


def test_cache_reads_and_the_commands_use_their_own_client(s3, storage, tmp_path):
    s3.store("pdf/a.pdf", b"%PDF a")
    pdfstore.local_pdf("a.pdf")
    assert s3.built == [pdfstore.CACHE]
    pdfstore.remote_listing()
    pdfstore.download_to("a.pdf", tmp_path / "sample.pdf")
    pdfstore.put_file("b.pdf", _write(storage / "b.pdf", b"%PDF b"))
    assert s3.built == [pdfstore.CACHE, pdfstore.BULK]


def test_the_cache_bound_is_the_documented_arithmetic():
    # get_object until its headers: 2 tries x (connect 5 + first byte 10) + one backoff <= 1 + 5
    headers = 2 * (5 + 10) + (1 + 5)
    # the body: the budget's deadline plus one piece that gets no byte for 10 s
    row_body, patient_body = 35 + 10, 300 + 10
    assert (pdfstore.CACHE_CONNECT_TIMEOUT_S, pdfstore.CACHE_READ_TIMEOUT_S,
            pdfstore.CACHE_MAX_RETRIES) == (5, 10, 1)
    assert (pdfstore.ROW_BUDGET.deadline_s, pdfstore.PATIENT_BUDGET.deadline_s) == (35, 300)
    assert pdfstore.cache_download_bound_s() == max(headers, row_body) == 45            # the default
    assert pdfstore.cache_download_bound_s(pdfstore.ROW_BUDGET) == 45
    assert pdfstore.cache_download_bound_s(pdfstore.PATIENT_BUDGET) == max(headers, patient_body) == 310


class _Clock:
    """A monotonic clock that moves ``step`` seconds at every reading."""

    def __init__(self, step):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def test_a_cache_download_past_its_deadline_fails_and_leaves_nothing(s3, storage, monkeypatch):
    s3.store("pdf/slow.pdf", b"%PDF" + b"x" * (20 * pdfstore.PIECE_BYTES))
    monkeypatch.setattr(pdfstore, "_clock", _Clock(step=10.0))     # each piece "takes" 10 s
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("slow.pdf")                                # the row budget: 35 s
    assert pdfstore.TOO_SLOW.format(seconds=35) in str(exc.value)
    assert not (storage / "slow.pdf").exists()
    assert _leftovers(storage) == []


def test_a_patient_download_may_take_longer_than_the_row_budget(s3, storage, monkeypatch):
    """The web app and tag requeue: a large PDF on a slow but healthy link (here about 200 s)
    comes down and stays in the cache, where the row budget gives up after 35 s."""
    data = b"%PDF" + b"x" * (20 * pdfstore.PIECE_BYTES)
    s3.store("pdf/slow.pdf", data)
    monkeypatch.setattr(pdfstore, "_clock", _Clock(step=10.0))     # each piece "takes" 10 s
    path = pdfstore.local_pdf("slow.pdf", budget=pdfstore.PATIENT_BUDGET)
    assert path.read_bytes() == data and _leftovers(storage) == []
    assert s3.built == [pdfstore.CACHE]                             # the same quick socket waits


def test_a_patient_download_still_has_a_deadline(s3, storage, monkeypatch):
    s3.store("pdf/slow.pdf", b"%PDF" + b"x" * (40 * pdfstore.PIECE_BYTES))
    monkeypatch.setattr(pdfstore, "_clock", _Clock(step=10.0))     # 40 pieces: about 400 s
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("slow.pdf", budget=pdfstore.PATIENT_BUDGET)
    assert pdfstore.TOO_SLOW.format(seconds=300) in str(exc.value)
    assert not (storage / "slow.pdf").exists() and _leftovers(storage) == []


def test_a_download_for_the_commands_has_no_deadline(s3, tmp_path, monkeypatch):
    data = b"%PDF" + b"x" * (20 * pdfstore.PIECE_BYTES)
    s3.store("pdf/big.pdf", data)
    monkeypatch.setattr(pdfstore, "_clock", _Clock(step=10.0))
    assert pdfstore.download_to("big.pdf", tmp_path / "big.pdf") == len(data)


def test_the_body_is_read_in_small_pieces(s3, storage, monkeypatch):
    s3.store("pdf/a.pdf", b"%PDF" * 10)
    sizes = []
    from research_desk.core.tests import fake_s3
    real_iter = fake_s3.FakeBody.iter_chunks

    def iter_chunks(self, chunk_size=1024):
        sizes.append(chunk_size)
        return real_iter(self, chunk_size)

    monkeypatch.setattr(fake_s3.FakeBody, "iter_chunks", iter_chunks)
    pdfstore.local_pdf("a.pdf")
    # small pieces: the deadline is checked between pieces, so one piece is the most it overruns
    assert sizes == [pdfstore.PIECE_BYTES] and pdfstore.PIECE_BYTES == 64 * 1024


# ── a 404 is "no such object" only when the store says NoSuchKey ─────────────

_NO_SUCH_KEY = ('<?xml version="1.0" encoding="UTF-8"?><Error><Code>NoSuchKey</Code>'
                '<Message>The specified key does not exist.</Message><Key>pdf/a.pdf</Key></Error>')


@pytest.mark.parametrize("headers,body", [
    ({}, b""),                                                       # no body at all
    ({"Content-Type": "text/plain"}, b"Not Found"),                  # a proxy's plain text
    ({"Content-Type": "text/html"}, b"<html><body><h1>404 Not Found</h1></body></html>"),
], ids=["empty", "plain-text", "html"])
def test_the_real_client_reads_a_404_without_no_such_key_as_unavailable(monkeypatch, s3, storage,
                                                                         headers, body):
    client, sent = _wire_client(lambda request: AWSResponse(request.url, 404, headers, _Raw(body)),
                                purpose=pdfstore.CACHE)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("a.pdf")
    assert "HTTP 404" in str(exc.value)
    assert not (storage / "a.pdf").exists() and _leftovers(storage) == []
    _assert_no_secrets(str(exc.value))


def test_the_real_client_reads_no_such_key_as_file_missing(monkeypatch, s3, storage):
    client, _ = _wire_client(lambda request: AWSResponse(
        request.url, 404, {"Content-Type": "application/xml"}, _Raw(_NO_SUCH_KEY.encode())),
        purpose=pdfstore.CACHE)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.local_pdf("a.pdf")
    assert exc.value.message == FILE_MISSING


# ── keys and the wire, stricter (finding 8 of the package A review) ─────────

def test_a_backslash_is_a_folder_separator_on_every_system(s3, storage):
    """A ``file_path`` written with ``\\`` names the same object on Windows and on Linux (where a
    backslash is an ordinary character): the key is built from ``/`` only."""
    assert pdfstore._relative_text("2026\\05\\1_a.pdf") == "2026/05/1_a.pdf"
    assert pdfstore._relative_text(Path("2026") / "05" / "1_a.pdf") == "2026/05/1_a.pdf"
    assert pdfstore.object_name("2026\\05\\1_a.pdf") == "2026/05/1_a.pdf"
    s3.store("pdf/2026/05/1_a.pdf", b"%PDF bs")
    assert pdfstore.local_pdf("2026\\05\\1_a.pdf") == storage / "2026" / "05" / "1_a.pdf"
    with pytest.raises(PDFNotFound) as exc:
        pdfstore.object_name("..\\outside.pdf")
    assert exc.value.message == NOT_IN_STORAGE


def _listing_xml(entries, *, truncated=False, token=None, encoded=True):
    items = "".join(
        f"<Contents><Key>{key}</Key><Size>{size}</Size>"
        + (f"<ETag>&quot;{etag}&quot;</ETag>" if etag is not None else "")
        + "</Contents>"
        for key, size, etag in entries)
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<Name>{BUCKET}</Name><Prefix>pdf%2F</Prefix><KeyCount>{len(entries)}</KeyCount>"
            "<MaxKeys>1000</MaxKeys>"
            + ("<EncodingType>url</EncodingType>" if encoded else "")
            + f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>"
            + (f"<NextContinuationToken>{token}</NextContinuationToken>" if token else "")
            + f"{items}</ListBucketResult>").encode("utf-8")


def test_the_real_listing_follows_a_token_with_plus_slash_and_equals(monkeypatch, s3):
    from urllib.parse import parse_qs, urlsplit

    token = "1ab+c/d/ef==+"
    etag = "0123456789abcdef0123456789abcdef"

    def answer(request):
        query = parse_qs(urlsplit(request.url).query, keep_blank_values=True)
        if "continuation-token" not in query:
            return AWSResponse(request.url, 200, {}, _Raw(_listing_xml(
                [("pdf/1_first.pdf", 1, etag)], truncated=True, token=token)))
        assert query["continuation-token"] == [token]           # sent back byte for byte
        assert "continuation-token=1ab%2Bc%2Fd%2Fef%3D%3D%2B" in request.url
        return AWSResponse(request.url, 200, {}, _Raw(_listing_xml([("pdf/2_second.pdf", 2, etag)])))

    client, sent = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    assert pdfstore.remote_listing() == {"1_first.pdf": (1, etag), "2_second.pdf": (2, etag)}
    assert len(sent) == 2


def test_the_real_listing_decodes_keys_encoded_the_quote_plus_way(monkeypatch, s3):
    """S3 encodes listed keys form-style: a space as ``+``, a ``+`` as ``%2B``, ``&`` as ``%26``."""
    from urllib.parse import quote_plus

    names = ["1_a+b c.pdf", "2_R&D 리포트.pdf", "3_a %2B b.pdf", "4_x&amp;y.pdf"]
    etag = "0123456789abcdef0123456789abcdef"

    def answer(request):
        return AWSResponse(request.url, 200, {}, _Raw(_listing_xml(
            [(quote_plus("pdf/" + name, safe="/"), number, etag)
             for number, name in enumerate(names)])))

    client, _ = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    assert sorted(pdfstore.remote_listing()) == sorted(names)


def test_the_real_listing_reads_an_ampersand_sent_as_an_xml_entity(monkeypatch, s3):
    """A store that does not encode the keys (no ``EncodingType`` in the answer) sends ``&`` as
    ``&amp;``; nothing is URL-decoded then (a ``+`` stays a ``+``)."""
    etag = "0123456789abcdef0123456789abcdef"

    def answer(request):
        return AWSResponse(request.url, 200, {}, _Raw(_listing_xml(
            [("pdf/3_R&amp;D a+b.pdf", 7, etag)], encoded=False)))

    client, _ = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    assert pdfstore.remote_listing() == {"3_R&D a+b.pdf": (7, etag)}


def test_a_put_retried_after_a_503_sends_the_whole_file_again(monkeypatch, s3, storage):
    data = b"%PDF-1.7 " + bytes(range(256)) * 300
    bodies = []

    def answer(request):
        body = request.body
        bodies.append(body.read() if hasattr(body, "read") else bytes(body or b""))
        if len(bodies) == 1:
            return AWSResponse(request.url, 503, {"Content-Type": "application/xml"}, _Raw(
                b"<?xml version='1.0' encoding='UTF-8'?><Error><Code>ServiceUnavailable</Code>"
                b"<Message>Please try again.</Message></Error>"))
        return AWSResponse(request.url, 200, {"ETag": f'"{md5_hex(data)}"'}, _Raw(b""))

    client, sent = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    pdfstore.upload_pdf("1_a.pdf", _write(storage / "1_a.pdf", data))
    assert len(sent) == 2 and bodies == [data, data]
    for request in sent:
        headers = {key.lower(): value for key, value in request.headers.items()}
        assert str(int(headers["content-length"])) == str(len(data))


def test_a_put_answered_without_an_etag_is_not_an_upload(monkeypatch, s3, storage):
    client, _ = _wire_client(lambda request: AWSResponse(request.url, 200, {}, _Raw(b"")))
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.upload_pdf("1_a.pdf", _write(storage / "1_a.pdf", b"%PDF"))
    assert pdfstore.STORED_DIFFERS in str(exc.value)


def test_a_get_answered_without_an_etag_keeps_nothing(monkeypatch, s3, storage):
    """No ETag: nothing to check the bytes against, so nothing is put in the cache."""
    data = b"%PDF-1.4 no etag"
    client, _ = _wire_client(lambda request: AWSResponse(
        request.url, 200, {"Content-Length": str(len(data))}, _Raw(data)), purpose=pdfstore.CACHE)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.local_pdf("1_a.pdf")
    assert pdfstore.NO_ETAG in str(exc.value)
    assert not (storage / "1_a.pdf").exists() and _leftovers(storage) == []


def test_a_listed_object_without_an_etag_matches_no_file(monkeypatch, s3):
    def answer(request):
        return AWSResponse(request.url, 200, {}, _Raw(_listing_xml([("pdf/1_a.pdf", 4, None)])))

    client, _ = _wire_client(answer)
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: client)
    listing = pdfstore.remote_listing()
    assert listing == {"1_a.pdf": (4, "")}
    assert not pdfstore.etag_matches(listing["1_a.pdf"][1], md5_hex(b"%PDF"))


def test_the_fake_listing_hands_out_opaque_tokens_and_refuses_others(s3):
    for number in range(5):
        s3.store(f"pdf/{number}.pdf", b"%PDF")
    assert sorted(pdfstore.remote_listing()) == [f"{number}.pdf" for number in range(5)]
    tokens = [kwargs["ContinuationToken"] for name, kwargs in s3.calls
              if name == "list_objects_v2" and kwargs["ContinuationToken"]]
    assert len(tokens) == 2 and all(set("+/=") & set(token) for token in tokens)
    with pytest.raises(Exception) as exc:
        s3.list_objects_v2(Bucket=BUCKET, Prefix="pdf/", ContinuationToken="1")
    assert "InvalidArgument" in str(exc.value)


def test_the_fake_can_leave_out_the_etag(s3, storage):
    s3.store("pdf/a.pdf", b"%PDF")
    s3.no_etag.add("pdf/a.pdf")
    assert pdfstore.remote_listing() == {"a.pdf": (4, "")}
    with pytest.raises(StorageUnavailable):
        pdfstore.local_pdf("a.pdf")


# ── doctor's one look at the bucket (check_bucket, the PROBE client) ────────

def _probe(monkeypatch, answer):
    """The remote store on, answered by a real PROBE client without a network; (sent, built)."""
    _remote_env(monkeypatch)
    client, sent = _wire_client(answer, purpose=pdfstore.PROBE)
    built = []

    def build(remote, purpose):
        built.append(purpose)
        return client

    monkeypatch.setattr(pdfstore, "_build_client", build)
    return sent, built


def test_the_real_probe_client_tries_once_with_short_waits():
    client, _ = _wire_client(lambda request: None, purpose=pdfstore.PROBE)
    config = client.meta.config
    assert client.meta.endpoint_url == ENDPOINT
    assert config.signature_version == "s3v4"
    assert config.s3["addressing_style"] == "path"
    assert (config.connect_timeout, config.read_timeout) == (5, 5)
    assert config.retries == {"total_max_attempts": 1, "mode": "standard"}


def test_check_bucket_sends_one_head_of_the_bucket(monkeypatch, storage):
    sent, built = _probe(monkeypatch, lambda request: AWSResponse(request.url, 200, {}, _Raw(b"")))
    assert pdfstore.check_bucket() is None
    (request,) = sent
    assert request.method == "HEAD"
    assert request.url.rstrip("/") == f"{ENDPOINT}/{BUCKET}"
    assert built == [pdfstore.PROBE]
    assert not storage.exists()   # nothing written, not even the cache folder


@pytest.mark.parametrize("status", [403, 404, 500])
def test_check_bucket_refused_missing_or_failing_is_unavailable_after_one_try(monkeypatch, storage,
                                                                               status):
    sent, _ = _probe(monkeypatch, lambda request: AWSResponse(request.url, status, {}, _Raw(b"")))
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.check_bucket()
    assert str(exc.value) == f"PDF 보관소 요청이 실패했습니다: head_bucket (ClientError {status} HTTP {status})"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__
    assert len(sent) == 1


def test_check_bucket_without_a_connection_names_no_secret(monkeypatch, storage):
    def answer(request):
        raise EndpointConnectionError(endpoint_url=f"{ENDPOINT}/{BUCKET} {ACCESS_KEY} {SECRET_KEY}")

    sent, _ = _probe(monkeypatch, answer)
    with pytest.raises(StorageUnavailable) as exc:
        pdfstore.check_bucket()
    assert str(exc.value).startswith("PDF 보관소 요청이 실패했습니다: head_bucket (EndpointConnectionError")
    _assert_no_secrets(str(exc.value))
    assert len(sent) == 1


def test_check_bucket_needs_the_remote_on_and_its_settings_right(monkeypatch, storage):
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.check_bucket()
    assert str(exc.value) == pdfstore.CONFIG_PREFIX + pdfstore.REMOTE_OFF
    _remote_env(monkeypatch, STORAGE_S3_SECRET_ACCESS_KEY="")
    with pytest.raises(StorageConfigError) as exc:
        pdfstore.check_bucket()
    assert "STORAGE_S3_SECRET_ACCESS_KEY" in str(exc.value)
    _assert_no_secrets(str(exc.value))
