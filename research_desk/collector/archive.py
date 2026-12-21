"""``python -m research_desk pdfs audit | push | verify``: the collected PDFs and the remote store.

The PDFs the collector saved in ``STORAGE_BASE_DIR`` are moved to (``push``) and checked against
(``verify``) the remote PDF store (``core.pdfstore``, S3-compatible, Cloudflare R2), and checked
against the ``reports`` rows that name them (``audit``). The rows are the collector's: this module
reads ``id, file_path, file_size_bytes, file_hash_sha256`` with Supabase REST, a new query per page
of 1000 keyed on ``id`` (``Storage.report_files_page``: ``gt(id, last)``, ``order(id)``,
``limit(1000)``) until a page comes back empty. Nothing here calls an AI or writes to the DB.

- ``audit [--hash]``: every row ↔ its local file. Problems: a ``file_path`` that fails the storage
  folder confinement or is not ``.pdf`` (``bad_path``), the same object name on more than one row
  (``duplicate_path``), no local file (``missing``), a size that differs from the row
  (``size_mismatch``) and, with ``--hash``, a SHA-256 that differs (``hash_mismatch``). Local files
  no row names are only counted (``notices.local_only``). The remote store settings are not read.
- ``push [--dry-run] [--limit N] [--concurrency N]``: each row's local file is read once for its
  size and SHA-256 (each must equal the row's — the size first, as in ``audit`` — or it is a
  problem and not uploaded) and its MD5; it is uploaded (one PUT with Content-MD5) when the store
  has no such object, a different size, or an ETag that is not that MD5 (a multipart ETag never
  is). Running it again uploads only what is still missing
  or wrong. ``--limit N`` stops after N uploads have started (the rest is ``unchecked``).
  ``--dry-run`` uploads nothing and counts ``would_upload``. Ctrl+C stops starting new files, waits
  for the ones in flight and still prints the JSON so far (``"interrupted": true``, exit 1). After
  ``MAX_FAILURES_IN_A_ROW`` failed uploads with no success between them it stops the same way
  (``"stopped": "upload_failures"``).
- ``verify [--sample N]``: every row ↔ the store's listing: present, same size as the row, and,
  when the local file is here, the ETag equal to the local MD5 (``etag_checked``; rows without a
  local file are ``size_only``, and still ``etag_mismatch`` when the ETag is not an md5). A present
  row without a size is ``notices.no_db_size``. Objects no row names are only counted
  (``notices.remote_only``). ``--sample N`` downloads N random present objects plus edge cases
  (the first object whose name has ``+``, ``%``, ``&``, ``#``, a space, a fullwidth bracket ``［``,
  decomposed Hangul, and the largest one) into a temporary folder and compares their SHA-256 with
  the rows.

stdout: one JSON object (the report). stderr: progress lines without file names, and the one-line
reasons below. Exit codes: 0 no problem; 1 at least one problem (the report says which and how
many), interrupted or stopped, or a failure (one line ``PDF 명령(pdfs …)을 마치지 못했습니다: …``
— the store's sentences carry no key or endpoint); 4 not ready (one line ``PDF 명령(pdfs …)을
시작하지 않았습니다. 이유: …``): no DB settings, or (push / verify) a wrong or switched-off remote
store setting or no boto3. Usage errors are argparse's 2.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from research_desk.collector.storage import build_storage
from research_desk.core import pdf, pdfstore, settings

PAGE_ROWS = 1000
CHUNK_BYTES = 1024 * 1024
CHECK_WORKERS = 4                    # audit / verify: local reads in parallel
MAX_FAILURES_IN_A_ROW = 20           # push stops after this many failed uploads with no success
EXAMPLES = 20                        # at most this many examples per kind in the report
PROGRESS_EVERY_S = 5.0

NOT_STARTED = 'PDF 명령(pdfs {command})을 시작하지 않았습니다. 이유: {reason}'
NOT_FINISHED = 'PDF 명령(pdfs {command})을 마치지 못했습니다: {reason}'
DB_REASON = 'DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다'
INTERRUPTED = '중단했습니다. 그때까지의 결과를 냅니다.'
TOO_MANY_FAILURES = '올리기가 {count}번 잇달아 실패해 멈췄습니다. 마지막 오류: {error}'

EDGE_CASES = (
    ('plus', lambda name: '+' in name),
    ('percent', lambda name: '%' in name),
    ('ampersand', lambda name: '&' in name),
    ('hash', lambda name: '#' in name),
    ('space', lambda name: ' ' in name),
    ('fullwidth_bracket', lambda name: '［' in name),
    ('decomposed_hangul', lambda name: any('\u1100' <= ch <= '\u11ff' for ch in name)),
)


class NotReady(Exception):
    """A setting the command needs is missing or wrong: exit 4, nothing done."""


# ── the rows ─────────────────────────────────────────────────────────────────

@dataclass
class Row:
    id: int
    file_path: Optional[str]
    size: Optional[int]
    sha256: Optional[str]
    name: Optional[str] = None       # the object name (the path under the folder, '/' form)
    path: Optional[Path] = None      # the local file (it may not exist)


def require_db() -> tuple[str, str]:
    """(SUPABASE_URL, SUPABASE_SERVICE_KEY); NotReady when either is missing or empty."""
    url, key = settings.supabase_url(), settings.supabase_service_key()
    if not url or not key:
        raise NotReady(DB_REASON)
    return url, key


def require_remote() -> None:
    """push / verify need the remote store: its settings right and switched on."""
    if pdfstore.remote_settings() is None:
        raise pdfstore.StorageConfigError(pdfstore.REMOTE_OFF)


def read_rows(progress: Callable[[int], None]) -> list[Row]:
    """Every ``reports`` row's file columns, in ``id`` order (keyset pages of PAGE_ROWS)."""
    url, key = require_db()
    storage = build_storage(url, key, settings.storage_base_dir())
    rows: list[Row] = []
    last: Optional[int] = None
    while True:
        page = storage.report_files_page(last, PAGE_ROWS)
        if not page:
            return rows
        for item in page:
            rows.append(Row(id=int(item['id']), file_path=item.get('file_path'),
                            size=_int_or_none(item.get('file_size_bytes')),
                            sha256=_lower_or_none(item.get('file_hash_sha256'))))
        last = rows[-1].id
        progress(len(rows))


def _int_or_none(value: Any) -> Optional[int]:
    return None if value is None else int(value)


def _lower_or_none(value: Any) -> Optional[str]:
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def locate_rows(rows: list[Row], report: 'Report') -> list[Row]:
    """Give each row its object name and local path; the rows to work on (one per name).

    A ``file_path`` that is empty, outside the storage folder or not ``.pdf`` is ``bad_path``; a
    name already taken by an earlier row is ``duplicate_path`` (a problem for audit, a notice for
    push and verify, which handle the name once).
    """
    base = settings.storage_base_dir()
    seen: dict[str, int] = {}
    unique: list[Row] = []
    for row in rows:
        try:
            if not row.file_path:
                raise pdf.PDFNotFound(pdf.NOT_IN_STORAGE)
            row.name = pdfstore.object_name(row.file_path)
        except pdf.PDFNotFound:
            report.problem('bad_path', row)
            continue
        row.path = base / row.name
        if row.name in seen:
            report.duplicate(row, first_id=seen[row.name])
            continue
        seen[row.name] = row.id
        unique.append(row)
    return unique


# ── the report ───────────────────────────────────────────────────────────────

@dataclass
class Report:
    command: str
    problem_kinds: tuple[str, ...]
    notice_kinds: tuple[str, ...]
    duplicates_are_problems: bool = False
    data: dict = field(default_factory=dict)
    problems: dict = field(default_factory=dict)
    notices: dict = field(default_factory=dict)
    examples: dict = field(default_factory=dict)
    interrupted: bool = False
    stopped: Optional[str] = None

    def __post_init__(self) -> None:
        self.problems = {kind: 0 for kind in self.problem_kinds}
        self.notices = {kind: 0 for kind in self.notice_kinds}

    def _example(self, kind: str, entry: dict) -> None:
        examples = self.examples.setdefault(kind, [])
        if len(examples) < EXAMPLES:
            examples.append(entry)

    def problem(self, kind: str, row: Optional[Row] = None, **detail: Any) -> None:
        self.problems[kind] += 1
        entry = {'id': row.id, 'file_path': row.file_path} if row is not None else {}
        self._example(kind, {**entry, **detail})

    def notice(self, kind: str, entry: Optional[dict] = None) -> None:
        self.notices[kind] += 1
        if entry is not None:
            self._example(kind, entry)

    def duplicate(self, row: Row, *, first_id: int) -> None:
        if self.duplicates_are_problems:
            self.problem('duplicate_path', row, same_as_id=first_id)
        else:
            self.notice('duplicate_path', {'id': row.id, 'file_path': row.file_path,
                                           'same_as_id': first_id})

    @property
    def problem_total(self) -> int:
        return sum(self.problems.values())

    def exit_code(self) -> int:
        return 1 if self.problem_total or self.interrupted or self.stopped else 0

    def as_json(self) -> dict:
        return {'command': self.command, **self.data, 'problems': dict(self.problems),
                'problem_total': self.problem_total, 'notices': dict(self.notices),
                'examples': {kind: self.examples[kind] for kind in sorted(self.examples)},
                'interrupted': self.interrupted, 'stopped': self.stopped}


def print_report(report: Report) -> None:
    data = report.as_json()
    try:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    except UnicodeEncodeError:
        # A piped stdout in the console's code page cannot show some file names.
        print(json.dumps(data, ensure_ascii=True, indent=2))
    sys.stdout.flush()


class Progress:
    """Progress lines on stderr, at most one every PROGRESS_EVERY_S seconds (no file names)."""

    def __init__(self, command: str):
        self.command = command
        self._last = 0.0

    def say(self, text: str, *, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last >= PROGRESS_EVERY_S:
            self._last = now
            print(f'pdfs {self.command}: {text}', file=sys.stderr, flush=True)


# ── running work in threads, Ctrl+C included ─────────────────────────────────

def drive(items: Iterable[Row], work: Callable[[Row], Any], workers: int,
          on_result: Callable[[Row, Any], None], *, keep_going: Callable[[], bool] = lambda: True,
          stop: Optional[threading.Event] = None) -> int:
    """``work(item)`` for each item in a pool of ``workers`` threads (at most twice that many
    queued), ``on_result(item, result)`` in this thread. New items are started only while
    ``keep_going()``. Returns how many items were started.

    Ctrl+C (KeyboardInterrupt in this thread): ``stop`` is set, queued items are cancelled, the
    running ones finish and are reported, then KeyboardInterrupt is raised again. The short waits
    let Ctrl+C through on Windows.
    """
    stop = stop or threading.Event()
    started = 0
    source = iter(items)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='pdfs') as pool:
        running: dict = {}
        exhausted = False
        try:
            while True:
                while not exhausted and len(running) < workers * 2 and keep_going() \
                        and not stop.is_set():
                    item = next(source, None)
                    if item is None:
                        exhausted = True
                        break
                    running[pool.submit(work, item)] = item
                    started += 1
                if not running:
                    return started
                done, _ = wait(list(running), timeout=0.5, return_when=FIRST_COMPLETED)
                for future in done:
                    # the result first: a Ctrl+C that lands while it is read leaves the item in
                    # ``running``, so the handler below still reports it
                    result = future.result()
                    on_result(running.pop(future), result)
        except KeyboardInterrupt:
            stop.set()
            for future in list(running):
                if future.cancel():
                    running.pop(future)
                    started -= 1
            for future in list(running):
                try:
                    result = future.result()
                except BaseException:   # no result (Ctrl+C in that work too): report the others
                    continue
                on_result(running.pop(future), result)
            raise
        except BaseException:
            stop.set()            # a failure: start nothing more (the queued items are dropped)
            for future in running:
                future.cancel()
            raise


def digests(path: Path) -> tuple[int, str, bytes]:
    """(size, SHA-256 hex, raw MD5) of the file, read once."""
    sha256, md5, size = hashlib.sha256(), hashlib.md5(), 0
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b''):
            sha256.update(chunk)
            md5.update(chunk)
            size += len(chunk)
    return size, sha256.hexdigest(), md5.digest()


def _error_text(exc: BaseException) -> str:
    return ' '.join(f'{type(exc).__name__}: {exc}'.split())


def _remote_listing(progress: Progress) -> dict[str, tuple[int, str]]:
    remote = pdfstore.remote_listing(
        progress=lambda count: progress.say(f'보관소 목록 읽는 중… {count:,}개'))
    progress.say(f'보관소 목록 {len(remote):,}개', force=True)
    return remote


# ── audit ────────────────────────────────────────────────────────────────────

AUDIT_PROBLEMS = ('bad_path', 'duplicate_path', 'missing', 'read_failed', 'size_mismatch',
                  'hash_mismatch')
AUDIT_NOTICES = ('local_only', 'no_db_size', 'no_db_hash')


def audit(args: argparse.Namespace, report: Report, progress: Progress) -> None:
    rows = read_rows(lambda count: progress.say(f'DB 행 읽는 중… {count:,}행'))
    progress.say(f'DB 행 {len(rows):,}행', force=True)
    unique = locate_rows(rows, report)
    base = settings.storage_base_dir()
    report.data.update({'rows': len(rows), 'files': len(unique), 'hash_checked': bool(args.hash),
                        'storage_dir_exists': base.is_dir(), 'present': 0,
                        'db_bytes': sum(row.size or 0 for row in unique)})
    counts = {'done': 0}

    def check(row: Row):
        """('missing',) / ('read_failed', error) / ('present', size, SHA-256 or None)."""
        if not row.path.is_file():
            return ('missing',)
        try:
            size = row.path.stat().st_size
            return ('present', size, digests(row.path)[1] if args.hash else None)
        except OSError as exc:
            return ('read_failed', _error_text(exc))

    def record(row: Row, result) -> None:
        counts['done'] += 1
        if result[0] == 'missing':
            report.problem('missing', row)
        elif result[0] == 'read_failed':
            report.data['present'] += 1
            report.problem('read_failed', row, error=result[1])
        else:
            _, size, sha256 = result
            report.data['present'] += 1
            if row.size is None:
                report.notice('no_db_size')
            elif size != row.size:
                report.problem('size_mismatch', row, db_size=row.size, local_size=size)
            if args.hash and row.sha256 is None:
                report.notice('no_db_hash')
            elif args.hash and sha256 != row.sha256 and (row.size is None or size == row.size):
                report.problem('hash_mismatch', row)
        progress.say(f'확인 {counts["done"]:,}/{len(unique):,}, 문제 {report.problem_total:,}')

    drive(unique, check, CHECK_WORKERS, record)
    progress.say(f'확인 {counts["done"]:,}/{len(unique):,}, 문제 {report.problem_total:,}', force=True)

    if base.is_dir():
        named = {os.path.normcase(row.name) for row in rows if row.name}
        for folder, _, files in os.walk(base):
            for file_name in files:
                relative = (Path(folder) / file_name).relative_to(base).as_posix()
                if os.path.normcase(relative) not in named:
                    report.notice('local_only', {'file': relative})


# ── push ─────────────────────────────────────────────────────────────────────

PUSH_PROBLEMS = ('bad_path', 'missing_local', 'read_failed', 'size_mismatch', 'hash_mismatch',
                 'upload_failed')
PUSH_NOTICES = ('duplicate_path', 'no_db_hash')


@dataclass
class _PushState:
    limit: Optional[int]
    dry_run: bool
    stop: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    reserved: int = 0

    def limit_reached(self) -> bool:
        with self.lock:
            return self.limit is not None and self.reserved >= self.limit


def push(args: argparse.Namespace, report: Report, progress: Progress) -> None:
    rows = read_rows(lambda count: progress.say(f'DB 행 읽는 중… {count:,}행'))
    progress.say(f'DB 행 {len(rows):,}행', force=True)
    unique = locate_rows(rows, report)
    remote = _remote_listing(progress)
    report.data.update({
        'dry_run': bool(args.dry_run), 'limit': args.limit, 'concurrency': args.concurrency,
        'rows': len(rows), 'files': len(unique), 'remote_before': len(remote),
        'uploaded': 0, 'uploaded_bytes': 0, 'would_upload': 0, 'already': 0,
        'reasons': {'missing': 0, 'size': 0, 'etag': 0}, 'deferred': 0, 'unchecked': 0})
    state = _PushState(limit=args.limit, dry_run=bool(args.dry_run))
    counts = {'done': 0, 'failed_in_a_row': 0}

    def work(row: Row):
        if state.stop.is_set():
            return ('unchecked',)
        if not row.path.is_file():
            return ('missing_local',)
        try:
            size, sha256, md5 = digests(row.path)
        except OSError as exc:
            return ('read_failed', _error_text(exc))
        if row.size is not None and size != row.size:       # audit's rule: the size first
            return ('size_mismatch', size)
        if row.sha256 is not None and sha256 != row.sha256:
            return ('hash_mismatch', size)
        stored = remote.get(row.name)
        if stored is not None and stored[0] == size and pdfstore.etag_matches(stored[1], md5.hex()):
            return ('already',)
        reason = 'missing' if stored is None else 'size' if stored[0] != size else 'etag'
        with state.lock:
            if state.limit is not None and state.reserved >= state.limit:
                return ('deferred',)
            state.reserved += 1
        if state.dry_run:
            return ('would_upload', reason, size)
        if state.stop.is_set():
            return ('unchecked',)
        try:
            pdfstore.put_file(row.name, row.path, md5=md5)
        except pdfstore.StorageUnavailable as exc:
            return ('upload_failed', str(exc))
        except OSError as exc:      # the file was locked or removed after it was read: its problem
            return ('read_failed', _error_text(exc))
        return ('uploaded', reason, size)

    def record(row: Row, result) -> None:
        kind = result[0]
        counts['done'] += 1
        if kind in ('uploaded', 'would_upload'):
            report.data[kind] += 1
            report.data['reasons'][result[1]] += 1
            if kind == 'uploaded':
                report.data['uploaded_bytes'] += result[2]
                counts['failed_in_a_row'] = 0
        elif kind in ('already', 'deferred', 'unchecked'):
            report.data[kind] += 1
        elif kind == 'missing_local':
            report.problem('missing_local', row)
        elif kind == 'read_failed':
            report.problem('read_failed', row, error=result[1])
        elif kind in ('hash_mismatch', 'size_mismatch'):
            report.problem(kind, row, db_size=row.size, local_size=result[1])
        elif kind == 'upload_failed':
            report.problem('upload_failed', row, error=result[1])
            counts['failed_in_a_row'] += 1
            if counts['failed_in_a_row'] >= MAX_FAILURES_IN_A_ROW and not report.stopped:
                report.stopped = 'upload_failures'
                state.stop.set()
                print(TOO_MANY_FAILURES.format(count=MAX_FAILURES_IN_A_ROW, error=result[1]),
                      file=sys.stderr, flush=True)
        if row.sha256 is None and kind not in ('missing_local', 'unchecked'):
            report.notice('no_db_hash')
        say()

    def say(force: bool = False) -> None:
        data = report.data
        moved = data['would_upload'] if state.dry_run else data['uploaded']
        verb = '올릴 것' if state.dry_run else '올림'
        progress.say(f'확인 {counts["done"]:,}/{len(unique):,}, {verb} {moved:,}, '
                     f'이미 있음 {data["already"]:,}, 문제 {report.problem_total:,}', force=force)

    try:
        drive(unique, work, args.concurrency, record,
              keep_going=lambda: not state.limit_reached(), stop=state.stop)
    finally:
        report.data['unchecked'] += len(unique) - counts['done']
        report.data['limit_reached'] = state.limit_reached()
        say(force=True)


# ── verify ───────────────────────────────────────────────────────────────────

VERIFY_PROBLEMS = ('bad_path', 'missing_remote', 'size_mismatch', 'etag_mismatch', 'read_failed',
                   'sample_mismatch', 'sample_failed')
VERIFY_NOTICES = ('duplicate_path', 'remote_only', 'no_db_size', 'no_db_hash')

# The ETag of an object put in one PUT: its md5 in hex. Anything else (multipart ``…-N``, another
# shape) cannot be checked against a file by any download.
_MD5_ETAG = re.compile(r'[0-9a-f]{32}')


def choose(population: list[Row], count: int) -> list[Row]:
    """``count`` random rows of ``population`` (all of them when there are fewer)."""
    if count >= len(population):
        return list(population)
    return random.SystemRandom().sample(population, count)


def verify(args: argparse.Namespace, report: Report, progress: Progress) -> None:
    rows = read_rows(lambda count: progress.say(f'DB 행 읽는 중… {count:,}행'))
    progress.say(f'DB 행 {len(rows):,}행', force=True)
    unique = locate_rows(rows, report)
    remote = _remote_listing(progress)
    report.data.update({'rows': len(rows), 'files': len(unique), 'remote_objects': len(remote),
                        'present': 0, 'etag_checked': 0, 'size_only': 0})
    present: list[Row] = []
    counts = {'done': 0}

    def check(row: Row):
        stored = remote.get(row.name)
        if stored is None or (row.size is not None and stored[0] != row.size):
            return stored, None
        if not row.path.is_file():
            return stored, None
        try:
            return stored, pdfstore.file_md5(row.path).hex()
        except OSError as exc:
            return stored, exc

    def record(row: Row, result) -> None:
        stored, md5 = result
        counts['done'] += 1
        if stored is None:
            report.problem('missing_remote', row)
        elif row.size is not None and stored[0] != row.size:
            report.data['present'] += 1
            report.problem('size_mismatch', row, db_size=row.size, remote_size=stored[0])
        else:
            report.data['present'] += 1
            present.append(row)
            if row.size is None:
                report.notice('no_db_size')
            if isinstance(md5, OSError):
                report.problem('read_failed', row, error=_error_text(md5))
            elif md5 is None:
                report.data['size_only'] += 1
                if not _MD5_ETAG.fullmatch(stored[1]):
                    report.problem('etag_mismatch', row, etag=stored[1], local_md5=None,
                                   multipart='-' in stored[1])
            else:
                report.data['etag_checked'] += 1
                if not pdfstore.etag_matches(stored[1], md5):
                    report.problem('etag_mismatch', row, etag=stored[1], local_md5=md5,
                                   multipart='-' in stored[1])
        progress.say(f'확인 {counts["done"]:,}/{len(unique):,}, 문제 {report.problem_total:,}')

    drive(unique, check, CHECK_WORKERS, record)
    progress.say(f'확인 {counts["done"]:,}/{len(unique):,}, 문제 {report.problem_total:,}', force=True)

    named = {row.name for row in rows if row.name}
    for name in sorted(remote):
        if name not in named:
            report.notice('remote_only', {'name': name})

    if args.sample:
        sample(args.sample, sorted(present, key=lambda row: row.id), remote, report, progress)


def sample(count: int, present: list[Row], remote: dict[str, tuple[int, str]], report: Report,
           progress: Progress) -> None:
    """Download the edge cases and ``count`` random present objects; SHA-256 against the rows."""
    picked: list[Row] = []
    edges: dict[str, Optional[int]] = {}
    for kind, matches in EDGE_CASES:
        row = next((row for row in present if matches(row.name)), None)
        edges[kind] = row.id if row is not None else None
        if row is not None and row not in picked:
            picked.append(row)
    largest = max(present, key=lambda row: (remote[row.name][0], -row.id), default=None)
    edges['largest'] = largest.id if largest is not None else None
    if largest is not None and largest not in picked:
        picked.append(largest)
    picked += choose([row for row in present if row not in picked], count)
    result = {'requested': count, 'checked': 0, 'matched': 0, 'edge_cases': edges}
    report.data['sample'] = result
    with tempfile.TemporaryDirectory(prefix='pdfs-verify-') as folder:
        for number, row in enumerate(picked, 1):
            target = Path(folder) / f'{row.id}.pdf'
            try:
                pdfstore.download_to(row.name, target)
                sha256 = digests(target)[1]
            except (pdfstore.StorageUnavailable, pdf.PDFNotFound, OSError) as exc:
                report.problem('sample_failed', row, error=_error_text(exc))
                continue
            finally:
                target.unlink(missing_ok=True)
            result['checked'] += 1
            if row.sha256 is None:
                report.notice('no_db_hash')
            elif sha256 == row.sha256:
                result['matched'] += 1
            else:
                report.problem('sample_mismatch', row)
            progress.say(f'표본 {number:,}/{len(picked):,}')
    progress.say(f'표본 {result["checked"]:,}개 받음, 일치 {result["matched"]:,}', force=True)


# ── the command ──────────────────────────────────────────────────────────────

COMMANDS = {
    'audit': (audit, AUDIT_PROBLEMS, AUDIT_NOTICES, True),
    'push': (push, PUSH_PROBLEMS, PUSH_NOTICES, False),
    'verify': (verify, VERIFY_PROBLEMS, VERIFY_NOTICES, False),
}


def main(args: argparse.Namespace) -> int:
    """Run ``pdfs <args.pdfs_command>``; the exit code."""
    command = args.pdfs_command
    run, problems, notices, duplicates_are_problems = COMMANDS[command]
    settings.load_env()
    report = Report(command, problems, notices, duplicates_are_problems=duplicates_are_problems)
    progress = Progress(command)
    try:
        require_db()
        if command != 'audit':
            require_remote()
        run(args, report, progress)
    except NotReady as exc:
        print(NOT_STARTED.format(command=command, reason=exc), file=sys.stderr)
        return 4
    except pdfstore.StorageConfigError as exc:
        print(NOT_STARTED.format(command=command, reason=exc), file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        report.interrupted = True
        print(INTERRUPTED, file=sys.stderr, flush=True)
    except Exception as exc:   # one line, no traceback: the store's texts carry no secrets
        print(NOT_FINISHED.format(command=command, reason=_error_text(exc)), file=sys.stderr)
        return 1
    print_report(report)
    return report.exit_code()
