"""An in-memory stand-in for the boto3 S3 client: exactly the calls ``core.pdfstore`` makes.

- ``put_object(Bucket, Key, Body, ContentLength, ContentMD5, ContentType)``: reads the file handle,
  refuses a wrong length or Content-MD5 like a real store (``BadDigest``), returns the md5 ETag in
  double quotes.
- ``get_object(Bucket, Key)``: ``NoSuchKey`` / ``NoSuchBucket`` errors, a body with
  ``iter_chunks``/``close``, ``ContentLength`` and the quoted ETag. ``body_options`` cuts a body
  short (``cut_at``) or raises in the middle (``fail_at`` + ``fail_with``).
- ``get_paginator("list_objects_v2")``: follows ``NextContinuationToken`` while ``IsTruncated``,
  as botocore's paginator does. A page holds ``page_size`` keys (fewer than ``MaxKeys``), in the
  store's order (UTF-8 bytes). Tokens are opaque strings with ``+``, ``/`` and ``=`` in them, like
  a real store's; a token it did not hand out is ``InvalidArgument``. Any argument other than
  Bucket / Prefix / MaxKeys / ContinuationToken (``EncodingType`` included) fails the call.
- ``no_etag``: keys whose GET and listing entry come without an ETag.

Errors are real ``botocore.exceptions.ClientError``. ``errors[operation]`` is raised on every call
of that operation; ``calls`` records each call (the body as its type, not its bytes). Any other
method — ``upload_file``, multipart calls — does not exist, so using one fails the test.
"""
from __future__ import annotations

import base64
import hashlib
import threading
from typing import Optional

from botocore.exceptions import ClientError


# Remote store settings for tests that switch the store on (``remote_store``). The values look
# like real ones so a test can check that none of them reaches an error text or a log.
TEST_ENDPOINT_HOST = "0f1e2d3c4b5a69788796a5b4c3d2e1f0.r2.cloudflarestorage.com"
REMOTE_ENV = {
    "STORAGE_REMOTE": "s3",
    "STORAGE_S3_ENDPOINT": f"https://{TEST_ENDPOINT_HOST}",
    "STORAGE_S3_BUCKET": "research-pdfs",
    "STORAGE_S3_ACCESS_KEY_ID": "test-access-key-id-4f2a",
    "STORAGE_S3_SECRET_ACCESS_KEY": "test-secret-access-key-9c1b",
}
REMOTE_SECRETS = (TEST_ENDPOINT_HOST, REMOTE_ENV["STORAGE_S3_ACCESS_KEY_ID"],
                  REMOTE_ENV["STORAGE_S3_SECRET_ACCESS_KEY"])


def remote_store(monkeypatch, **overrides) -> "FakeS3":
    """Switch the remote PDF store on for one test: ``REMOTE_ENV`` (plus ``overrides``; None
    deletes a name) and ``core.pdfstore._build_client`` handing out a new in-memory bucket, which
    is returned."""
    from research_desk.core import pdfstore

    for name, value in (REMOTE_ENV | overrides).items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    fake = FakeS3(bucket=REMOTE_ENV["STORAGE_S3_BUCKET"])
    monkeypatch.setattr(pdfstore, "_build_client", lambda remote, purpose: fake)
    pdfstore.reset_clients()
    return fake


def without_boto3(monkeypatch) -> None:
    """As if boto3 and botocore were not installed: the up-front check of ``core.pdfstore``
    (``find_spec``, which imports nothing) finds neither."""
    from research_desk.core import pdfstore

    real = pdfstore.find_spec

    def find_spec(name, *args):
        return None if name.split(".")[0] in ("boto3", "botocore") else real(name, *args)

    monkeypatch.setattr(pdfstore, "find_spec", find_spec)


def client_error(code: str, status: int, operation: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": f"{code} (fake)"},
                        "ResponseMetadata": {"HTTPStatusCode": status}}, operation)


def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class FakeBody:
    """A streaming body: ``iter_chunks`` and ``close`` (botocore's StreamingBody has both)."""

    def __init__(self, data: bytes, *, cut_at: Optional[int] = None, fail_at: Optional[int] = None,
                 fail_with: Optional[BaseException] = None):
        self._data = data
        self._cut_at = cut_at
        self._fail_at = fail_at
        self._fail_with = fail_with
        self.closed = False

    def iter_chunks(self, chunk_size: int = 1024):
        end = len(self._data) if self._cut_at is None else self._cut_at
        sent = 0
        while sent < end:
            if self._fail_at is not None and sent >= self._fail_at:
                raise self._fail_with or ConnectionResetError("connection reset (fake)")
            piece = self._data[sent:min(sent + chunk_size, end)]
            sent += len(piece)
            yield piece

    def close(self) -> None:
        self.closed = True


class FakePaginator:
    def __init__(self, client: "FakeS3"):
        self._client = client

    def paginate(self, **kwargs):
        token = None
        while True:
            args = dict(kwargs)
            if token is not None:
                args["ContinuationToken"] = token
            page = self._client.list_objects_v2(**args)
            yield page
            if not page.get("IsTruncated"):
                return
            token = page["NextContinuationToken"]


class FakeS3:
    def __init__(self, bucket: str = "research-pdfs", page_size: int = 2):
        self.bucket = bucket
        self.page_size = page_size
        self.objects: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}          # key → stored ETag (unquoted) when not the md5
        self.put_etag: Optional[str] = None      # ETag put_object answers with, when not the md5
        self.no_etag: set[str] = set()           # keys answered without an ETag
        self._tokens: dict[str, int] = {}        # continuation token handed out → next index
        self.errors: dict[str, BaseException] = {}
        self.body_options: dict = {}
        self.calls: list[tuple[str, dict]] = []
        self.before_get = None                   # called with the key inside get_object
        self._lock = threading.Lock()

    # ── test helpers ──
    def store(self, key: str, data: bytes, etag: Optional[str] = None) -> None:
        self.objects[key] = data
        if etag is not None:
            self.etags[key] = etag

    def etag(self, key: str) -> str:
        return self.etags.get(key) or md5_hex(self.objects[key])

    def count(self, operation: str) -> int:
        return sum(1 for name, _ in self.calls if name == operation)

    def _call(self, operation: str, kwargs: dict) -> None:
        with self._lock:
            self.calls.append((operation, kwargs))
        if operation in self.errors:
            raise self.errors[operation]

    def _check_bucket(self, bucket: str, operation: str) -> None:
        if bucket != self.bucket:
            raise client_error("NoSuchBucket", 404, operation)

    # ── the S3 calls core.pdfstore makes ──
    def put_object(self, *, Bucket, Key, Body, ContentLength, ContentMD5, ContentType):
        self._call("put_object", {"Bucket": Bucket, "Key": Key, "Body": type(Body),
                                  "ContentLength": ContentLength, "ContentMD5": ContentMD5,
                                  "ContentType": ContentType})
        self._check_bucket(Bucket, "PutObject")
        assert not isinstance(Body, (bytes, bytearray)), "the body must be a file handle"
        assert Body.tell() == 0, "the body must be sent from its start"
        data = Body.read()
        if len(data) != ContentLength:
            raise client_error("IncompleteBody", 400, "PutObject")
        if base64.b64encode(hashlib.md5(data).digest()).decode("ascii") != ContentMD5:
            raise client_error("BadDigest", 400, "PutObject")
        self.objects[Key] = data
        self.etags.pop(Key, None)
        return {"ETag": f'"{self.put_etag or md5_hex(data)}"',
                "ResponseMetadata": {"HTTPStatusCode": 200}}

    def get_object(self, *, Bucket, Key):
        self._call("get_object", {"Bucket": Bucket, "Key": Key})
        self._check_bucket(Bucket, "GetObject")
        if self.before_get is not None:
            self.before_get(Key)
        if Key not in self.objects:
            raise client_error("NoSuchKey", 404, "GetObject")
        data = self.objects[Key]
        response = {"Body": FakeBody(data, **self.body_options), "ContentLength": len(data),
                    "ContentType": "application/pdf"}
        if Key not in self.no_etag:
            response["ETag"] = f'"{self.etag(Key)}"'
        return response

    def list_objects_v2(self, *, Bucket, Prefix="", MaxKeys=1000, ContinuationToken=None):
        self._call("list_objects_v2", {"Bucket": Bucket, "Prefix": Prefix, "MaxKeys": MaxKeys,
                                       "ContinuationToken": ContinuationToken})
        self._check_bucket(Bucket, "ListObjectsV2")
        keys = sorted((key for key in self.objects if key.startswith(Prefix)),
                      key=lambda key: key.encode("utf-8"))
        if ContinuationToken is None:
            start = 0
        elif ContinuationToken in self._tokens:
            start = self._tokens[ContinuationToken]
        else:
            raise client_error("InvalidArgument", 400, "ListObjectsV2")
        take = min(self.page_size, MaxKeys)
        page = keys[start:start + take]
        truncated = start + take < len(keys)
        response = {"IsTruncated": truncated, "KeyCount": len(page), "MaxKeys": MaxKeys,
                    "Name": Bucket, "Prefix": Prefix}
        if page:
            response["Contents"] = [
                {"Key": key, "Size": len(self.objects[key]), "StorageClass": "STANDARD",
                 **({} if key in self.no_etag else {"ETag": f'"{self.etag(key)}"'})}
                for key in page]
        if truncated:
            token = "1/" + base64.b64encode(hashlib.sha256(
                f"{Prefix}|{start + take}|{len(self._tokens)}".encode()).digest()).decode() + "+"
            self._tokens[token] = start + take
            response["NextContinuationToken"] = token
        return response

    def get_paginator(self, operation: str) -> FakePaginator:
        self._call("get_paginator", {"operation": operation})
        assert operation == "list_objects_v2"
        return FakePaginator(self)
