"""``pdfs audit | push | verify`` (collector/archive.py, spec 3.2 and 6.4).

Every test runs the command through the entry (``research_desk.cli.main``) with an in-memory
``reports`` table behind ``core.db.supabase_client`` and, for push / verify, an in-memory bucket
behind ``core.pdfstore`` (``core/tests/fake_s3.remote_store``). Files live under ``tmp_path``.
Nothing reaches a real DB or bucket.
"""
from __future__ import annotations

import hashlib
import io
import json
import threading
import unicodedata
from types import SimpleNamespace

import pytest

from research_desk.cli import main
from research_desk.collector import archive
from research_desk.core import db as core_db
from research_desk.core import pdfstore
from research_desk.core.tests.fake_s3 import (REMOTE_SECRETS, client_error, md5_hex, remote_store,
                                              without_boto3)

COLUMNS = ['id', 'file_path', 'file_size_bytes', 'file_hash_sha256']
DB_REASON = 'DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다'


class FakeQuery:
    def __init__(self, table: 'FakeReports'):
        self.table = table
        self.calls: list[tuple] = []

    def select(self, columns):
        self.calls.append(('select', columns))
        return self

    def gt(self, column, value):
        self.calls.append(('gt', column, value))
        return self

    def order(self, column):
        self.calls.append(('order', column))
        return self

    def limit(self, count):
        self.calls.append(('limit', count))
        return self

    def execute(self):
        assert [c[0] for c in self.calls if c[0] in ('select', 'order', 'limit')] == \
            ['select', 'order', 'limit'], self.calls
        (columns,) = [c[1] for c in self.calls if c[0] == 'select']
        rows = sorted(self.table.rows, key=lambda row: row['id'])
        for call in self.calls:
            if call[0] == 'gt':
                rows = [row for row in rows if row[call[1]] > call[2]]
        (limit,) = [c[1] for c in self.calls if c[0] == 'limit']
        rows = rows[:min(limit, self.table.max_rows)]
        return SimpleNamespace(data=[{name: row.get(name) for name in columns.split(',')}
                                     for row in rows])


class FakeReports:
    """``reports`` read through supabase-py: one fresh query per page is recorded in ``queries``.
    ``max_rows`` is the server's cap on one answer (PostgREST's max-rows)."""

    def __init__(self, rows=(), max_rows=1000):
        self.rows = list(rows)
        self.max_rows = max_rows
        self.queries: list[FakeQuery] = []

    def table(self, name):
        assert name == 'reports'
        query = FakeQuery(self)
        self.queries.append(query)
        return query


@pytest.fixture
def storage(tmp_path, monkeypatch):
    folder = tmp_path / 'reports'
    folder.mkdir()
    monkeypatch.setenv('STORAGE_BASE_DIR', str(folder))
    return folder


@pytest.fixture
def reports(monkeypatch):
    table = FakeReports()
    monkeypatch.setenv('SUPABASE_URL', 'https://example.supabase.test')
    monkeypatch.setenv('SUPABASE_SERVICE_KEY', 'service-key')
    made = []

    def client(url, key):
        made.append((url, key))
        return table

    monkeypatch.setattr(core_db, 'supabase_client', client)
    table.made = made
    return table


@pytest.fixture
def bucket(monkeypatch, storage):
    return remote_store(monkeypatch)


def add(reports, storage, rid, name, data=None, *, local=True, size=None, sha256=None):
    """A collected row (and its local file unless ``local`` is false)."""
    data = data if data is not None else f'%PDF-1.7 report {rid}'.encode()
    if local:
        (storage / name).parent.mkdir(parents=True, exist_ok=True)
        (storage / name).write_bytes(data)
    reports.rows.append({'id': rid, 'file_path': name,
                         'file_size_bytes': len(data) if size is None else size,
                         'file_hash_sha256': hashlib.sha256(data).hexdigest() if sha256 is None
                         else sha256, 'caption': 'not read'})
    return data


def run(capsys, *argv):
    """``pdfs <argv>``: (exit code, JSON report or None, stderr)."""
    code = main(['pdfs', *argv])
    out, err = capsys.readouterr()
    return code, (json.loads(out) if out else None), err


def no_names(err, names):
    assert not [name for name in names if name in err], err


# ── registration and readiness ───────────────────────────────────────────────

@pytest.mark.parametrize('argv', [['audit'], ['push'], ['verify']])
def test_without_db_settings_each_command_is_not_ready(argv, capsys, storage):
    code, report, err = run(capsys, *argv)
    assert (code, report) == (4, None)
    assert err == f'PDF 명령(pdfs {argv[0]})을 시작하지 않았습니다. 이유: {DB_REASON}\n'


@pytest.mark.parametrize('command', ['push', 'verify'])
def test_push_and_verify_need_the_remote_store_on(command, capsys, reports, storage):
    code, report, err = run(capsys, command)
    assert (code, report) == (4, None)
    assert err == (f'PDF 명령(pdfs {command})을 시작하지 않았습니다. 이유: PDF 보관소 설정 오류: '
                   '원격 보관소가 꺼져 있습니다(STORAGE_REMOTE=s3가 아닙니다)\n')
    assert reports.queries == []          # nothing read


@pytest.mark.parametrize('command', ['push', 'verify'])
def test_a_wrong_store_setting_is_not_ready_and_shows_no_secret(command, capsys, reports, storage,
                                                                monkeypatch):
    remote_store(monkeypatch, STORAGE_S3_ENDPOINT='http://example.com/path')
    code, report, err = run(capsys, command)
    assert (code, report) == (4, None)
    assert err.startswith(f'PDF 명령(pdfs {command})을 시작하지 않았습니다. 이유: PDF 보관소 설정 오류: ')
    assert 'STORAGE_S3_ENDPOINT' in err
    no_names(err, REMOTE_SECRETS + ('example.com',))


def test_audit_does_not_read_the_store_settings(capsys, reports, storage, monkeypatch):
    monkeypatch.setenv('STORAGE_REMOTE', 'wrong')
    add(reports, storage, 1, '1_a.pdf')
    code, report, _ = run(capsys, 'audit')
    assert code == 0 and report['present'] == 1


@pytest.mark.parametrize('argv', [['push', '--limit', '0'], ['push', '--concurrency', '0'],
                                  ['push', '--concurrency', '33'], ['verify', '--sample', '-1'],
                                  ['audit', '--sample', '1'], ['bogus'], []])
def test_bad_arguments_are_usage_errors(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(['pdfs', *argv])
    assert exc.value.code == 2


# ── reading the rows ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('max_rows', [1000, 700])
def test_rows_are_read_by_id_pages_each_with_a_fresh_query(capsys, reports, storage, max_rows):
    reports.max_rows = max_rows
    for rid in range(1, 2346):
        reports.rows.append({'id': rid * 3, 'file_path': f'{rid}_x.pdf', 'file_size_bytes': 1,
                             'file_hash_sha256': None})
    code, report, _ = run(capsys, 'audit')
    assert report['rows'] == 2345 and report['problems']['missing'] == 2345
    assert reports.made == [('https://example.supabase.test', 'service-key')]
    pages = [[c for c in q.calls if c[0] == 'gt'] for q in reports.queries]
    assert pages[0] == []
    ids = sorted(row['id'] for row in reports.rows)
    step = min(1000, max_rows)
    full_pages = -(-2345 // step)
    # each next page starts after the last id of the page before
    assert [p[0][2] for p in pages[1:]] == [ids[min(step * k, 2345) - 1]
                                            for k in range(1, full_pages + 1)]
    assert all(('select', ','.join(COLUMNS)) in q.calls and ('order', 'id') in q.calls
               and ('limit', 1000) in q.calls for q in reports.queries)
    assert len(reports.queries) == -(-2345 // step) + 1        # until an empty page


# ── audit ────────────────────────────────────────────────────────────────────

def test_audit_of_matching_files_is_0_and_names_local_only_files_as_a_notice(capsys, reports, storage):
    add(reports, storage, 1, '1_a.pdf')
    add(reports, storage, 2, 'sub/2_b.pdf')
    (storage / '_dryrun_106126_p1-1.png').write_bytes(b'png')
    code, report, err = run(capsys, 'audit')
    assert code == 0
    assert report['command'] == 'audit'
    assert (report['rows'], report['files'], report['present'], report['hash_checked']) == (2, 2, 2, False)
    assert report['problem_total'] == 0
    assert report['notices']['local_only'] == 1
    assert report['examples'] == {'local_only': [{'file': '_dryrun_106126_p1-1.png'}]}
    assert report['interrupted'] is False and report['stopped'] is None
    no_names(err, ['1_a.pdf', '2_b.pdf', '_dryrun'])


def test_audit_problems(capsys, reports, storage):
    add(reports, storage, 1, '1_ok.pdf')
    add(reports, storage, 2, '2_gone.pdf', local=False)
    add(reports, storage, 3, '3_short.pdf', size=999)
    add(reports, storage, 4, '4_changed.pdf', sha256='0' * 64)
    reports.rows.append({'id': 5, 'file_path': '1_ok.pdf', 'file_size_bytes': 1,
                         'file_hash_sha256': None})
    for rid, path in ((6, '../outside.pdf'), (7, 'notes.txt'), (8, None), (9, '')):
        reports.rows.append({'id': rid, 'file_path': path, 'file_size_bytes': 1,
                             'file_hash_sha256': None})

    code, plain, _ = run(capsys, 'audit')
    code_hash, hashed, _ = run(capsys, 'audit', '--hash')

    assert (code, code_hash) == (1, 1)
    assert plain['problems'] == {'bad_path': 4, 'duplicate_path': 1, 'missing': 1, 'read_failed': 0,
                                 'size_mismatch': 1, 'hash_mismatch': 0}
    assert hashed['problems']['hash_mismatch'] == 1
    assert hashed['problem_total'] == 8
    assert plain['examples']['duplicate_path'] == [{'id': 5, 'file_path': '1_ok.pdf', 'same_as_id': 1}]
    assert plain['examples']['size_mismatch'] == [
        {'id': 3, 'file_path': '3_short.pdf', 'db_size': 999,
         'local_size': len(b'%PDF-1.7 report 3')}]
    assert [e['id'] for e in hashed['examples']['hash_mismatch']] == [4]
    assert [e['id'] for e in plain['examples']['bad_path']] == [6, 7, 8, 9]


def test_examples_are_capped_but_counts_are_not(capsys, reports, storage):
    for rid in range(1, 31):
        add(reports, storage, rid, f'{rid}_x.pdf', local=False)
    code, report, _ = run(capsys, 'audit')
    assert report['problems']['missing'] == 30
    assert len(report['examples']['missing']) == archive.EXAMPLES == 20


# ── push ─────────────────────────────────────────────────────────────────────

TRICKY = ['10_Korea+Investor+Relations.pdf', '11_100%.pdf', '12_a&b.pdf', '13_#1.pdf',
          '14_two words.pdf', '15_동국제약［086450］.pdf',
          unicodedata.normalize('NFD', '16_자동차_삼성증권.pdf')]


def test_push_uploads_what_is_missing_then_finds_everything_there(capsys, reports, storage, bucket):
    data = {name: add(reports, storage, rid, name) for rid, name in enumerate(TRICKY, 10)}
    bucket.store('pdf/elsewhere.pdf', b'not a row')

    code, first, err = run(capsys, 'push', '--concurrency', '3')
    again_code, again, _ = run(capsys, 'push')

    assert (code, again_code) == (0, 0)
    assert {key[len('pdf/'):]: value for key, value in bucket.objects.items()
            if key != 'pdf/elsewhere.pdf'} == data
    assert (first['uploaded'], first['already'], first['reasons']) == (
        7, 0, {'missing': 7, 'size': 0, 'etag': 0})
    assert first['uploaded_bytes'] == sum(len(v) for v in data.values())
    assert (first['remote_before'], first['concurrency'], first['dry_run']) == (1, 3, False)
    assert (again['uploaded'], again['already'], again['remote_before']) == (0, 7, 8)
    assert bucket.count('put_object') == 7
    no_names(err, TRICKY)


def test_push_fixes_a_wrong_size_or_a_wrong_etag_and_skips_a_matching_one(capsys, reports, storage,
                                                                          bucket):
    good = add(reports, storage, 1, '1_good.pdf')
    add(reports, storage, 2, '2_short.pdf', b'%PDF-1.7 whole')
    same_size = add(reports, storage, 3, '3_corrupt.pdf', b'%PDF-1.7 right')
    multipart = add(reports, storage, 4, '4_multipart.pdf')
    bucket.store('pdf/1_good.pdf', good)
    bucket.store('pdf/2_short.pdf', b'%PDF')
    bucket.store('pdf/3_corrupt.pdf', b'%PDF-1.7 wrong')            # same size, other content
    bucket.store('pdf/4_multipart.pdf', multipart, etag=md5_hex(multipart) + '-2')

    code, report, _ = run(capsys, 'push')

    assert code == 0
    assert (report['uploaded'], report['already']) == (3, 1)
    assert report['reasons'] == {'missing': 0, 'size': 1, 'etag': 2}
    assert bucket.objects['pdf/3_corrupt.pdf'] == same_size
    assert bucket.etag('pdf/4_multipart.pdf') == md5_hex(multipart)


def test_push_does_not_upload_a_file_that_differs_from_its_row(capsys, reports, storage, bucket):
    add(reports, storage, 1, '1_changed.pdf', sha256='f' * 64)
    add(reports, storage, 2, '2_gone.pdf', local=False)
    reports.rows.append({'id': 3, 'file_path': '../x.pdf', 'file_size_bytes': 1,
                         'file_hash_sha256': None})
    code, report, _ = run(capsys, 'push')
    assert code == 1
    assert report['problems'] == {'bad_path': 1, 'missing_local': 1, 'read_failed': 0,
                                  'size_mismatch': 0, 'hash_mismatch': 1, 'upload_failed': 0}
    assert bucket.count('put_object') == 0


def test_push_without_a_row_hash_checks_the_size_and_notes_it(capsys, reports, storage, bucket):
    add(reports, storage, 1, '1_a.pdf')
    add(reports, storage, 2, '2_b.pdf', size=3)
    for row in reports.rows:
        row['file_hash_sha256'] = None
    code, report, _ = run(capsys, 'push')
    assert code == 1
    assert (report['uploaded'], report['problems']['size_mismatch']) == (1, 1)
    assert report['notices']['no_db_hash'] == 2


def test_push_refuses_a_file_whose_size_differs_from_the_row_even_with_the_same_hash(
        capsys, reports, storage, bucket):
    """audit's rule: a size that differs from the row is a problem whatever the hash says."""
    add(reports, storage, 1, '1_a.pdf', size=3)               # right SHA-256, wrong size
    add(reports, storage, 2, '2_b.pdf', size=4, sha256='d' * 64)   # both wrong: the size first
    code, report, _ = run(capsys, 'push')
    assert code == 1
    assert {k: v for k, v in report['problems'].items() if v} == {'size_mismatch': 2}
    assert sorted(e['id'] for e in report['examples']['size_mismatch']) == [1, 2]
    assert bucket.count('put_object') == 0 and report['uploaded'] == 0


def test_dry_run_uploads_nothing(capsys, reports, storage, bucket):
    for rid in range(1, 6):
        add(reports, storage, rid, f'{rid}_a.pdf')
    code, report, _ = run(capsys, 'push', '--dry-run', '--limit', '2')
    assert code == 0
    assert bucket.count('put_object') == 0
    assert (report['would_upload'], report['uploaded'], report['limit_reached']) == (2, 0, True)
    assert report['would_upload'] + report['deferred'] + report['unchecked'] == 5


def test_limit_stops_after_n_uploads_and_a_second_run_goes_on(capsys, reports, storage, bucket):
    for rid in range(1, 26):
        add(reports, storage, rid, f'{rid}_a.pdf')
    code, first, _ = run(capsys, 'push', '--limit', '4', '--concurrency', '2')
    assert code == 0
    assert (first['uploaded'], first['limit'], first['limit_reached']) == (4, 4, True)
    assert first['already'] + first['deferred'] + first['unchecked'] + 4 == 25
    assert bucket.count('put_object') == 4
    code, second, _ = run(capsys, 'push')
    assert code == 0 and (second['uploaded'], second['already']) == (21, 4)


def test_uploads_run_in_worker_threads(capsys, reports, storage, bucket, monkeypatch):
    add(reports, storage, 1, '1_a.pdf')
    threads = []
    real = pdfstore.put_file
    monkeypatch.setattr(pdfstore, 'put_file',
                        lambda *a, **k: threads.append(threading.current_thread().name) or real(*a, **k))
    run(capsys, 'push')
    assert threads and threads[0].startswith('pdfs') and threads[0] != threading.main_thread().name


def test_a_failed_upload_is_a_problem_without_secrets(capsys, reports, storage, bucket):
    add(reports, storage, 1, '1_a.pdf')
    bucket.errors['put_object'] = client_error('AccessDenied', 403, 'PutObject')
    code, report, err = run(capsys, 'push')
    assert code == 1
    assert report['problems']['upload_failed'] == 1
    (example,) = report['examples']['upload_failed']
    assert example['error'].startswith('PDF 보관소 요청이 실패했습니다: put_object')
    no_names(json.dumps(report, ensure_ascii=False) + err, REMOTE_SECRETS)


@pytest.mark.parametrize('error', [PermissionError(13, 'Access is denied'),
                                   FileNotFoundError(2, 'No such file or directory')],
                         ids=['locked', 'gone'])
def test_a_file_that_cannot_be_read_while_uploading_is_its_own_problem(capsys, reports, storage,
                                                                      bucket, monkeypatch, error):
    """The file was read for its hashes, then locked or removed before the PUT opened it: that
    file is ``read_failed``, the others are still uploaded and the report is still printed."""
    for rid in range(1, 5):
        add(reports, storage, rid, f'{rid}_a.pdf')
    real = pdfstore.put_file

    def put_file(name, path, md5=None):
        if name == '2_a.pdf':
            raise error
        return real(name, path, md5=md5)

    monkeypatch.setattr(pdfstore, 'put_file', put_file)
    code, report, err = run(capsys, 'push', '--concurrency', '1')
    assert code == 1
    assert report['uploaded'] == 3 and report['problem_total'] == 1
    assert report['problems']['read_failed'] == 1 and report['problems']['upload_failed'] == 0
    (example,) = report['examples']['read_failed']
    assert example['id'] == 2 and example['error'].startswith(type(error).__name__ + ': ')
    assert report['stopped'] is None and report['interrupted'] is False
    assert sorted(bucket.objects) == ['pdf/1_a.pdf', 'pdf/3_a.pdf', 'pdf/4_a.pdf']
    assert '마치지 못했습니다' not in err


def test_push_stops_after_failures_in_a_row(capsys, reports, storage, bucket, monkeypatch):
    monkeypatch.setattr(archive, 'MAX_FAILURES_IN_A_ROW', 3)
    for rid in range(1, 41):
        add(reports, storage, rid, f'{rid}_a.pdf')
    bucket.errors['put_object'] = client_error('SlowDown', 503, 'PutObject')
    code, report, err = run(capsys, 'push', '--concurrency', '1')
    assert code == 1
    assert report['stopped'] == 'upload_failures'
    assert report['problems']['upload_failed'] < 40
    assert report['unchecked'] > 0
    assert '올리기가 3번 잇달아 실패해 멈췄습니다' in err


def test_ctrl_c_prints_the_report_so_far(capsys, reports, storage, bucket, monkeypatch):
    for rid in range(1, 31):
        add(reports, storage, rid, f'{rid}_a.pdf')
    real = pdfstore.put_file
    calls = []

    def interrupted_on_the_third(*args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    monkeypatch.setattr(pdfstore, 'put_file', interrupted_on_the_third)
    code, report, err = run(capsys, 'push', '--concurrency', '1')
    assert code == 1
    assert report['interrupted'] is True
    assert report['uploaded'] == 2
    assert report['uploaded'] + report['unchecked'] + report['already'] <= 30
    assert '중단했습니다' in err


def test_a_listing_that_fails_ends_with_one_line_and_1(capsys, reports, storage, bucket):
    add(reports, storage, 1, '1_a.pdf')
    bucket.errors['list_objects_v2'] = client_error('InvalidAccessKeyId', 403, 'ListObjectsV2')
    code, report, err = run(capsys, 'push')
    assert (code, report) == (1, None)
    assert err.splitlines()[-1].startswith(
        'PDF 명령(pdfs push)을 마치지 못했습니다: StorageUnavailable: PDF 보관소 요청이 실패했습니다: '
        'list_objects_v2')
    assert 'InvalidAccessKeyId' in err
    no_names(err, REMOTE_SECRETS)


# ── verify ───────────────────────────────────────────────────────────────────

def pushed(capsys, reports, storage, names):
    for rid, name in enumerate(names, 1):
        add(reports, storage, rid, name)
    assert run(capsys, 'push')[0] == 0


def test_verify_after_push_is_0_with_etag_and_size_only_counts(capsys, reports, storage, bucket):
    pushed(capsys, reports, storage, ['1_a.pdf', '2_b.pdf', '3_c.pdf'])
    (storage / '3_c.pdf').unlink()                      # a cold PC has no local copy
    bucket.store('pdf/stray.pdf', b'x')
    code, report, _ = run(capsys, 'verify')
    assert code == 0
    assert (report['present'], report['etag_checked'], report['size_only']) == (3, 2, 1)
    assert report['remote_objects'] == 4
    assert report['notices']['remote_only'] == 1
    assert report['examples']['remote_only'] == [{'name': 'stray.pdf'}]
    assert 'sample' not in report


def test_verify_problems(capsys, reports, storage, bucket):
    pushed(capsys, reports, storage, ['1_a.pdf', '2_b.pdf', '3_c.pdf', '4_d.pdf'])
    del bucket.objects['pdf/1_a.pdf']
    bucket.store('pdf/2_b.pdf', b'%PDF-short')
    data = bucket.objects['pdf/3_c.pdf']
    bucket.store('pdf/3_c.pdf', data, etag=md5_hex(data) + '-1')
    (storage / '4_d.pdf').write_bytes(b'%PDF-1.7 report 9')     # same size, other content
    code, report, _ = run(capsys, 'verify')
    assert code == 1
    assert {k: v for k, v in report['problems'].items() if v} == {
        'missing_remote': 1, 'size_mismatch': 1, 'etag_mismatch': 2}
    multipart = {e['id']: e['multipart'] for e in report['examples']['etag_mismatch']}
    assert multipart == {3: True, 4: False}


def test_verify_without_the_local_files_still_rejects_an_etag_that_is_no_md5(capsys, reports,
                                                                             storage, bucket):
    """A cold PC (no local copies) cannot compare md5s, but an ETag that is not a single-PUT md5
    (multipart, or not 32 hex digits) cannot be checked by any download either."""
    pushed(capsys, reports, storage, ['1_a.pdf', '2_b.pdf', '3_c.pdf', '4_d.pdf'])
    for name in ('1_a.pdf', '2_b.pdf', '3_c.pdf', '4_d.pdf'):
        (storage / name).unlink()
    bucket.store('pdf/2_b.pdf', bucket.objects['pdf/2_b.pdf'],
                 etag=md5_hex(bucket.objects['pdf/2_b.pdf']) + '-2')
    bucket.store('pdf/3_c.pdf', bucket.objects['pdf/3_c.pdf'], etag='notanmd5')
    bucket.store('pdf/4_d.pdf', bucket.objects['pdf/4_d.pdf'], etag='0' * 31)   # one digit short
    code, report, _ = run(capsys, 'verify')
    assert code == 1
    assert (report['present'], report['etag_checked'], report['size_only']) == (4, 0, 4)
    assert {k: v for k, v in report['problems'].items() if v} == {'etag_mismatch': 3}
    examples = {e['id']: (e['local_md5'], e['multipart']) for e in report['examples']['etag_mismatch']}
    assert examples == {2: (None, True), 3: (None, False), 4: (None, False)}


def test_sample_takes_the_edge_cases_the_largest_and_random_ones(capsys, reports, storage, bucket,
                                                                 monkeypatch):
    names = TRICKY + ['20_plain.pdf', '21_plain.pdf', '22_plain.pdf']
    pushed(capsys, reports, storage, names)
    big = b'%PDF-1.7 ' + b'x' * 5000
    add(reports, storage, 30, '30_big.pdf', big)
    bucket.store('pdf/30_big.pdf', big)
    fetched = []
    bucket.before_get = fetched.append
    monkeypatch.setattr(archive, 'choose', lambda rows, count: rows[:count])
    code, report, err = run(capsys, 'verify', '--sample', '2')
    assert code == 0
    sample = report['sample']
    assert sample['edge_cases'] == {'plus': 1, 'percent': 2, 'ampersand': 3, 'hash': 4,
                                    'space': 5, 'fullwidth_bracket': 6, 'decomposed_hangul': 7,
                                    'largest': 30}
    assert (sample['requested'], sample['checked'], sample['matched']) == (2, 10, 10)
    assert len(fetched) == 10 and len(set(fetched)) == 10
    assert 'pdf/' + TRICKY[-1] in fetched                    # the NFD name, byte for byte
    no_names(err, names)


def test_verify_notes_a_row_without_a_size(capsys, reports, storage, bucket):
    pushed(capsys, reports, storage, ['1_a.pdf', '2_b.pdf'])
    reports.rows[0]['file_size_bytes'] = None
    code, report, _ = run(capsys, 'verify')
    assert code == 0
    assert report['notices']['no_db_size'] == 1
    assert report['present'] == 2 and report['problem_total'] == 0


def test_sample_finds_content_that_differs_from_the_row(capsys, reports, storage, bucket):
    pushed(capsys, reports, storage, ['1_a.pdf'])
    bucket.store('pdf/1_a.pdf', b'%PDF-1.7 report 9')              # same size, consistent ETag
    (storage / '1_a.pdf').unlink()                                 # size-only: listing passes
    code, report, _ = run(capsys, 'verify', '--sample', '1')
    assert code == 1
    assert report['problems']['sample_mismatch'] == 1
    assert report['sample']['checked'] == 1 and report['sample']['matched'] == 0


def test_a_sample_that_cannot_be_downloaded_is_a_problem(capsys, reports, storage, bucket):
    pushed(capsys, reports, storage, ['1_a.pdf'])
    bucket.errors['get_object'] = client_error('InternalError', 500, 'GetObject')
    code, report, err = run(capsys, 'verify', '--sample', '1')
    assert code == 1
    assert report['problems']['sample_failed'] == 1
    no_names(json.dumps(report, ensure_ascii=False) + err, REMOTE_SECRETS)


def test_a_stdout_that_cannot_show_a_name_gets_the_same_json_escaped(reports, storage, monkeypatch):
    add(reports, storage, 1, '1_a.pdf', local=False)
    reports.rows[0]['file_path'] = '1_☃.pdf'
    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding='cp949', errors='strict', newline='\n')
    monkeypatch.setattr('sys.stdout', stdout)
    assert main(['pdfs', 'audit']) == 1
    stdout.flush()
    report = json.loads(raw.getvalue().decode('ascii'))
    assert report['examples']['missing'][0]['file_path'] == '1_☃.pdf'


@pytest.mark.parametrize('command', ['push', 'verify'])
def test_without_boto3_push_and_verify_are_not_ready(command, capsys, reports, storage, bucket,
                                                     monkeypatch):
    add(reports, storage, 1, '1_a.pdf')

    def no_boto3(remote, purpose):
        raise ImportError("No module named 'boto3'")

    monkeypatch.setattr(pdfstore, '_build_client', no_boto3)
    pdfstore.reset_clients()
    code, report, err = run(capsys, command)
    assert (code, report) == (4, None)
    assert err.splitlines()[-1] == (
        f'PDF 명령(pdfs {command})을 시작하지 않았습니다. 이유: PDF 보관소 설정 오류: '
        'boto3가 설치되어 있지 않습니다(pip install -r requirements.txt)')
    assert bucket.calls == []


@pytest.mark.parametrize('command', ['push', 'verify'])
def test_without_boto3_installed_push_and_verify_read_nothing(command, capsys, reports, storage,
                                                              bucket, monkeypatch):
    """boto3 not installed is a setting problem found before the DB is read (exit 4 = did
    nothing): no DB client, no query, no bucket call."""
    add(reports, storage, 1, '1_a.pdf')
    without_boto3(monkeypatch)
    code, report, err = run(capsys, command)
    assert (code, report) == (4, None)
    assert err == (f'PDF 명령(pdfs {command})을 시작하지 않았습니다. 이유: PDF 보관소 설정 오류: '
                   'boto3가 설치되어 있지 않습니다(pip install -r requirements.txt)\n')
    assert reports.made == [] and reports.queries == []
    assert bucket.calls == []


def test_without_boto3_installed_audit_still_runs(capsys, reports, storage, monkeypatch):
    remote_store(monkeypatch)
    without_boto3(monkeypatch)
    add(reports, storage, 1, '1_a.pdf')
    code, report, _ = run(capsys, 'audit')
    assert code == 0 and report['present'] == 1


def test_push_accounts_for_every_file(capsys, reports, storage, bucket):
    add(reports, storage, 1, '1_up.pdf')
    already = add(reports, storage, 2, '2_there.pdf')
    bucket.store('pdf/2_there.pdf', already)
    add(reports, storage, 3, '3_gone.pdf', local=False)
    add(reports, storage, 4, '4_changed.pdf', sha256='e' * 64)
    for rid in range(5, 9):
        add(reports, storage, rid, f'{rid}_later.pdf')
    reports.rows.append({'id': 9, 'file_path': '../x.pdf', 'file_size_bytes': 1,
                         'file_hash_sha256': None})
    code, report, _ = run(capsys, 'push', '--limit', '2', '--concurrency', '1')
    assert code == 1
    counted = (report['uploaded'] + report['already'] + report['deferred'] + report['unchecked']
               + report['problem_total'] - report['problems']['bad_path'])
    assert (report['files'], counted) == (8, 8)
    assert report['uploaded'] == 2 and report['already'] == 1


# ── drive: Ctrl+C while a result is being collected ──────────────────────────

class _InterruptedOnce(archive.ThreadPoolExecutor):
    """Futures whose ``result()`` raises KeyboardInterrupt once for ``item`` — as if Ctrl+C landed
    while the main thread was collecting that result — then returns it."""
    item = None

    def submit(self, work, item):
        future = super().submit(work, item)
        if item == self.item:
            real = future.result
            state = {'raised': False}

            def result(timeout=None):
                if not state['raised']:
                    state['raised'] = True
                    real(timeout)                      # the work is done
                    raise KeyboardInterrupt
                return real(timeout)

            future.result = result
        return future


def test_a_result_interrupted_while_collected_is_still_reported(monkeypatch):
    """The row ran (an upload may have happened): it must be reported, not left uncounted."""
    monkeypatch.setattr(_InterruptedOnce, 'item', 2)
    monkeypatch.setattr(archive, 'ThreadPoolExecutor', _InterruptedOnce)
    reported = []
    with pytest.raises(KeyboardInterrupt):
        archive.drive([1, 2, 3], lambda item: item * 10, 1,
                      lambda item, result: reported.append((item, result)))
    assert (2, 20) in reported and (1, 10) in reported


def test_work_that_raises_ctrl_c_does_not_hide_the_others(monkeypatch):
    """A KeyboardInterrupt out of one work item: the others still running are reported."""
    release = threading.Event()
    second_started = threading.Event()

    def work(item):
        if item == 1:
            second_started.wait(5)              # the other one is running, not just queued
            raise KeyboardInterrupt
        second_started.set()
        release.wait(5)
        return item * 10

    reported = []

    def on_result(item, result):
        reported.append((item, result))

    timer = threading.Timer(0.3, release.set)
    timer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            archive.drive([1, 2], work, 2, on_result)
    finally:
        timer.cancel()
        release.set()
    assert reported == [(2, 20)]
