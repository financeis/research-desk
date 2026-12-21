"""Test setup for ``doctor``: no real setting, file, network or process is ever reached.

- ``clean_env`` (autouse): every variable a check reads is deleted, the current folder and the home
  folder are temp folders (so ``./reports``, ``sessions/``, the default stock list path and the
  default favorites file never reach the real ones), the screen build path and the repository folder point into it, and every way out is a
  refusing fake that records the attempt: the REST check, the catalog read, the bucket probe,
  ``git`` and the PATH lookup. A test opts in by replacing the fake it needs.
- ``healthy``: every check of the ``full`` profile set up to pass, with the fake secret values of
  ``SECRETS`` in the environment (so a test can prove they never show).
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from research_desk.core import db, pdfstore
from research_desk.doctor import checks
from research_desk.domain.stocks import write_version
from research_desk.web import access

ENV = ('SUPABASE_URL', 'SUPABASE_SERVICE_KEY', 'SUPABASE_DB_URL', 'KRX_CSV_PATH', 'STORAGE_BASE_DIR',
       'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'LLM_MODEL_PHASE2', 'OPENAI_MODEL_PHASE2',
       'TELEGRAM_API_ID', 'TELEGRAM_API_HASH', 'TELEGRAM_CHANNEL', 'TELEGRAM_CHANNEL_ID',
       'TELEGRAM_SESSION_NAME', 'KIS_APP_KEY', 'KIS_APP_SECRET', 'KIS_BASE_URL', 'KIS_TOKEN_CACHE',
       'CODEX_BIN', 'WEB_HOST', 'WEB_PORT', 'WEB_ALLOWED_HOSTS', 'WEB_ALLOWED_ORIGINS',
       'WEB_AUTH_USERS', 'FAVORITES_PATH')

SERVICE_KEY = 'sb-service-key-SECRET-0001'
DB_PASSWORD = 'db-password-SECRET-0002'
DB_URL = f'postgresql://postgres.ref:{DB_PASSWORD}@pooler.example.invalid:6543/postgres'
OPENAI_KEY = 'sk-openai-SECRET-0003'
ANTHROPIC_KEY = 'sk-ant-SECRET-0004'
TELEGRAM_HASH = 'telegram-hash-SECRET-0005'
KIS_KEY = 'kis-app-key-SECRET-0006'
KIS_SECRET = 'kis-app-secret-SECRET-0007'
S3_ACCESS_KEY = 'r2-access-key-SECRET-0008'
S3_SECRET_KEY = 'r2-secret-key-SECRET-0009'
S3_ACCOUNT = 'f00dfeedcafe0123456789abcdef9999'
LOGIN_HASH = access.hash_password('a-long-test-password-0010', salt=bytes(range(16)))
SECRETS = (SERVICE_KEY, DB_PASSWORD, DB_URL, OPENAI_KEY, ANTHROPIC_KEY, TELEGRAM_HASH, KIS_KEY,
           KIS_SECRET, S3_ACCESS_KEY, S3_SECRET_KEY, S3_ACCOUNT, LOGIN_HASH)

HEADER_LINE = '"종목\n코드",종목명,시장,산업명(대),산업명(중),주요제품\n'
ROWS = ('005930,삼성전자,KOSPI,반도체,메모리반도체,DRAM/NAND\n'
        '016360,삼성증권,KOSPI,금융,증권,증권\n')


def assert_no_secrets(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text, secret


class Way:
    """A fake for one way out: refuses (and records) until a test gives it an answer."""

    def __init__(self, name: str):
        self.name = name
        self.calls = []
        self.answer = None   # a value, or an exception to raise

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.answer is None:
            raise AssertionError(f'doctor test reached {self.name} without opting in')
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / 'home'   # Path.home(): the default favorites file is never the real one
    home.mkdir()
    monkeypatch.setenv('USERPROFILE', str(home))   # Windows
    monkeypatch.setenv('HOME', str(home))          # elsewhere
    assert Path.home() == home
    monkeypatch.chdir(tmp_path)
    repository = tmp_path / 'repo'
    repository.mkdir()
    monkeypatch.setattr(checks, 'REPOSITORY', repository)
    monkeypatch.setattr(checks, 'FRONTEND_INDEX', repository / 'frontend' / 'dist' / 'index.html')

    ways = SimpleNamespace(rest=Way('the REST check'), catalog=Way('the DB catalog'),
                           bucket=Way('the bucket'), git=Way('git'), which={})

    async def public_names(url, **kwargs):
        return ways.catalog(url, **kwargs)

    monkeypatch.setattr(db, 'rest_status', ways.rest)
    monkeypatch.setattr(db, 'public_names', public_names)
    monkeypatch.setattr(pdfstore, 'check_bucket', ways.bucket)
    monkeypatch.setattr(checks, '_run_git', ways.git)
    monkeypatch.setattr(checks, 'shutil', SimpleNamespace(which=lambda name: ways.which.get(name)))
    yield ways
    unexpected = [way.name for way in (ways.rest, ways.catalog, ways.bucket, ways.git)
                  if way.answer is None and way.calls]
    assert not unexpected, f'reached without opting in: {unexpected}'


def write_stock_list(folder: Path, as_of: str = '2026-10-09') -> Path:
    path = folder / 'stocks' / 'krx.csv'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((HEADER_LINE + ROWS).encode('utf-8'))
    write_version(path, as_of)
    return path


@pytest.fixture
def healthy(clean_env, monkeypatch, tmp_path):
    """Every full-profile check set up to pass; returns the fakes (``clean_env``'s ways)."""
    ways = clean_env
    values = {
        'SUPABASE_URL': 'https://ref.supabase.co', 'SUPABASE_SERVICE_KEY': SERVICE_KEY,
        'SUPABASE_DB_URL': DB_URL, 'KRX_CSV_PATH': str(write_stock_list(tmp_path)),
        'STORAGE_BASE_DIR': str(tmp_path / 'reports'), 'OPENAI_API_KEY': OPENAI_KEY,
        'ANTHROPIC_API_KEY': ANTHROPIC_KEY, 'TELEGRAM_API_ID': '123456',
        'TELEGRAM_API_HASH': TELEGRAM_HASH, 'TELEGRAM_CHANNEL': 'research_channel',
        'KIS_APP_KEY': KIS_KEY, 'KIS_APP_SECRET': KIS_SECRET,
        'KIS_TOKEN_CACHE': str(tmp_path / 'kis_token.json'),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    (tmp_path / 'reports').mkdir()
    (tmp_path / 'sessions').mkdir()
    (tmp_path / 'sessions' / 'samstudy.session').write_bytes(b'')
    checks.FRONTEND_INDEX.parent.mkdir(parents=True)
    checks.FRONTEND_INDEX.write_text('<!doctype html>', encoding='utf-8')
    (checks.FRONTEND_INDEX.parent / 'assets').mkdir()
    (checks.REPOSITORY / '.git').mkdir()
    ways.rest.answer = 200
    ways.catalog.answer = (frozenset(checks.names.TABLES) | {'extra_table'},
                           frozenset(checks.names.FUNCTIONS) | {'extra_function'})
    ways.git.answer = subprocess.CompletedProcess(['git'], 0, stdout='.githooks\n', stderr='')
    ways.which.update({'git': 'C:/Program Files/Git/cmd/git.exe', 'codex': 'C:/npm/codex.cmd'})
    return ways


def remote_on(monkeypatch) -> None:
    """The remote PDF store on, with the fake secret values."""
    for name, value in {'STORAGE_REMOTE': 's3',
                        'STORAGE_S3_ENDPOINT': f'https://{S3_ACCOUNT}.r2.cloudflarestorage.com',
                        'STORAGE_S3_BUCKET': 'research-pdfs', 'STORAGE_S3_ACCESS_KEY_ID': S3_ACCESS_KEY,
                        'STORAGE_S3_SECRET_ACCESS_KEY': S3_SECRET_KEY}.items():
        monkeypatch.setenv(name, value)
