"""Tests for Storage.save_pdf_atomically — uses tmp_path; no Supabase needed.

Ported from the root tests/test_storage_files.py.
"""
from __future__ import annotations

import pytest

from research_desk.collector.storage import Storage


@pytest.fixture
def storage(tmp_path) -> Storage:
    """Storage with a None supabase client (filesystem-only tests)."""
    return Storage(supabase_client=None, base_dir=tmp_path)


def test_save_pdf_writes_file_to_base_dir(storage, tmp_path):
    target = storage.save_pdf_atomically(b'fake pdf content', '12345_report.pdf')
    assert target == tmp_path / '12345_report.pdf'
    assert target.read_bytes() == b'fake pdf content'


def test_save_pdf_creates_base_dir_if_missing(tmp_path):
    nested = tmp_path / 'nested' / 'dir'
    storage = Storage(supabase_client=None, base_dir=nested)
    target = storage.save_pdf_atomically(b'data', 'x.pdf')
    assert nested.exists()
    assert target.read_bytes() == b'data'


def test_save_pdf_is_atomic_no_partial_left_after_success(storage, tmp_path):
    storage.save_pdf_atomically(b'ok', '1_a.pdf')
    partials = list(tmp_path.glob('*.partial'))
    assert partials == []


def test_save_pdf_overwrites_existing_target(storage, tmp_path):
    target = tmp_path / 'dup.pdf'
    target.write_bytes(b'old')
    storage.save_pdf_atomically(b'new', 'dup.pdf')
    assert target.read_bytes() == b'new'


def test_save_pdf_overwrites_stale_partial(storage, tmp_path):
    # Simulate leftover from a previous interrupted run
    stale = tmp_path / 'fresh.pdf.partial'
    stale.write_bytes(b'leftover')
    storage.save_pdf_atomically(b'fresh', 'fresh.pdf')
    assert (tmp_path / 'fresh.pdf').read_bytes() == b'fresh'
    # Atomic rename should have consumed/replaced the .partial
    assert not stale.exists()



# === upload_pdf: the remote PDF store copy (core.pdfstore) ===

def test_upload_pdf_does_nothing_when_the_remote_store_is_off(storage, tmp_path):
    # research_desk/conftest.py fails any test that would build a real S3 client.
    target = storage.save_pdf_atomically(b'%PDF-1.7 body', '101_a.pdf')
    assert storage.upload_pdf('101_a.pdf', target) is None


def test_upload_pdf_puts_the_saved_file_under_the_prefix_once(storage, tmp_path, monkeypatch):
    import base64
    import hashlib

    from research_desk.core.tests.fake_s3 import remote_store
    monkeypatch.setenv('STORAGE_BASE_DIR', str(tmp_path))
    bucket = remote_store(monkeypatch)
    content = b'%PDF-1.7 body'
    target = storage.save_pdf_atomically(content, '101_a b+c.pdf')

    storage.upload_pdf('101_a b+c.pdf', target)

    assert bucket.objects == {'pdf/101_a b+c.pdf': content}
    (call,) = [c for c in bucket.calls if c[0] == 'put_object']
    assert call[1]['ContentMD5'] == base64.b64encode(hashlib.md5(content).digest()).decode()


def test_upload_pdf_failure_text_has_no_key_or_endpoint(storage, tmp_path, monkeypatch):
    from research_desk.core.pdfstore import StorageUnavailable
    from research_desk.core.tests.fake_s3 import REMOTE_SECRETS, client_error, remote_store
    monkeypatch.setenv('STORAGE_BASE_DIR', str(tmp_path))
    bucket = remote_store(monkeypatch)
    bucket.errors['put_object'] = client_error('AccessDenied', 403, 'PutObject')
    target = storage.save_pdf_atomically(b'%PDF-1.7 body', '101_a.pdf')

    with pytest.raises(StorageUnavailable) as exc:
        storage.upload_pdf('101_a.pdf', target)

    assert not [secret for secret in REMOTE_SECRETS if secret in str(exc.value)]
