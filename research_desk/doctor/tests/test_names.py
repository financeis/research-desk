"""doctor's copies stay equal to their sources: the DB name list (the structure check's table owners
and what ``migrations/*.sql`` create), the screen build path, the Telegram session file and the
codex lookup. A new migration fails here until ``doctor/names.py`` lists its tables and functions."""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import research_desk
from research_desk.collector import settings as collector_settings
from research_desk.core import llm
from research_desk.doctor import checks, names
from research_desk.features.analysis import settings as analysis_settings
from research_desk.features.companies import settings as companies_settings
from research_desk.tests.architecture_rules import TABLE_OWNERS
from research_desk.web import app as web_app

MIGRATIONS = Path(research_desk.__file__).resolve().parent.parent / 'migrations'

# Kept before conftest's clean_env points them into a temp folder.
FRONTEND_INDEX = checks.FRONTEND_INDEX
REPOSITORY = checks.REPOSITORY

_NAME = r'(?:"?public"?\s*\.\s*)?"?([a-z_][a-z0-9_]*)"?'
_CREATE_TABLE = re.compile(r'\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?' + _NAME, re.IGNORECASE)
_CREATE_FUNCTION = re.compile(r'\bcreate\s+(?:or\s+replace\s+)?function\s+' + _NAME, re.IGNORECASE)
_DROP_TABLE = re.compile(r'\bdrop\s+table\s+(?:if\s+exists\s+)?' + _NAME, re.IGNORECASE)
_DROP_FUNCTION = re.compile(r'\bdrop\s+function\s+(?:if\s+exists\s+)?' + _NAME, re.IGNORECASE)
_RENAME = re.compile(r'\brename\s+to\b', re.IGNORECASE)


def _sql_without_comments(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.DOTALL)
    return re.sub(r'--[^\n]*', ' ', text)


def migration_names() -> tuple[set[str], set[str]]:
    """(tables, functions) the migrations leave behind, in file order."""
    tables: set[str] = set()
    functions: set[str] = set()
    files = sorted(MIGRATIONS.glob('*.sql'))
    assert files, MIGRATIONS
    for path in files:
        sql = _sql_without_comments(path.read_text(encoding='utf-8'))
        assert not _RENAME.search(sql), f'{path.name} renames something: teach this test about it'
        tables |= {m.group(1).lower() for m in _CREATE_TABLE.finditer(sql)}
        functions |= {m.group(1).lower() for m in _CREATE_FUNCTION.finditer(sql)}
        tables -= {m.group(1).lower() for m in _DROP_TABLE.finditer(sql)}
        functions -= {m.group(1).lower() for m in _DROP_FUNCTION.finditer(sql)}
    return tables, functions


def test_the_name_list_has_no_repeats():
    assert len(set(names.TABLES)) == len(names.TABLES)
    assert len(set(names.FUNCTIONS)) == len(names.FUNCTIONS)


def test_the_tables_are_the_structure_checks_table_owners():
    assert set(names.TABLES) == set(TABLE_OWNERS)


def test_the_tables_and_functions_are_what_the_migrations_create():
    tables, functions = migration_names()
    assert set(names.TABLES) == tables
    assert set(names.FUNCTIONS) == functions


def test_the_migration_reader_sees_through_comments_and_spellings(tmp_path, monkeypatch):
    folder = tmp_path / 'migrations'
    folder.mkdir()
    (folder / '001_a.sql').write_text(
        '-- create table not_a_table (\n/* create function not_a_function() */\n'
        'CREATE TABLE reports (id int);\ncreate table if not exists public."b_table" ();\n'
        'create or replace function public.f_one(x int) returns int as $$ select 1 $$ language sql;\n',
        encoding='utf-8')
    (folder / '002_b.sql').write_text('drop table if exists b_table;\ndrop function public.f_one;\n'
                                      'create function f_two() returns int as $$ select 2 $$ language sql;\n',
                                      encoding='utf-8')
    monkeypatch.setattr(sys.modules[__name__], 'MIGRATIONS', folder)
    assert migration_names() == ({'reports'}, {'f_two'})


def test_the_screen_build_path_is_the_web_apps():
    assert FRONTEND_INDEX == web_app.DEFAULT_DIST / 'index.html'
    assert REPOSITORY == Path(research_desk.__file__).resolve().parent.parent


@pytest.mark.parametrize('layout', ['nothing', 'empty folder', 'index only', 'assets only', 'index and assets'])
def test_the_screen_build_is_ready_exactly_when_the_web_app_starts_and_serves_it(monkeypatch, tmp_path, layout):
    """The check says 정상 exactly when the web app starts on that folder and serves the screen."""
    dist = tmp_path / 'build' / 'dist'
    if layout != 'nothing':
        dist.mkdir(parents=True)
    if 'index' in layout:
        (dist / 'index.html').write_text('<!doctype html>', encoding='utf-8')
    if 'assets' in layout:
        (dist / 'assets').mkdir()
    monkeypatch.setattr(checks, 'FRONTEND_INDEX', dist / 'index.html')
    status, detail = checks.check_frontend('web', False)
    try:
        with TestClient(web_app.create_app(dist=dist)) as client:
            serves = client.get('/').status_code == 200
    except RuntimeError:   # Starlette refuses a dist folder without its assets folder
        serves = False
    assert (status == checks.OK) == serves, (layout, status, detail)
    assert serves == (layout == 'index and assets')


def test_the_session_file_is_the_collectors(monkeypatch):
    assert checks.SESSIONS_DIR == collector_settings.SESSIONS_DIR
    assert checks.DEFAULT_SESSION_NAME == collector_settings.DEFAULT_SESSION_NAME
    from telethon.sessions import sqlite

    assert checks.SESSION_EXTENSION == sqlite.EXTENSION
    assert checks.session_file() == Path('sessions/samstudy.session')
    monkeypatch.setenv('TELEGRAM_SESSION_NAME', 'desk')
    assert checks.session_file() == Path('sessions/desk.session')


@pytest.mark.parametrize('value', [None, '', '   ', 'desk', ' desk ', 'desk.session'])
def test_the_session_file_is_the_one_collect_opens(monkeypatch, value):
    """``collect``'s own settings, then Telethon's rule (``.session`` added unless already there)."""
    for name, fake in {'TELEGRAM_API_ID': '12345', 'TELEGRAM_API_HASH': 'fake-hash-0000',
                       'TELEGRAM_CHANNEL': 'fake_channel', 'SUPABASE_URL': 'https://fake.supabase.co',
                       'SUPABASE_SERVICE_KEY': 'fake-service-key-0000'}.items():
        monkeypatch.setenv(name, fake)
    for name in ('STORAGE_REMOTE', 'TELEGRAM_CHANNEL_ID', 'INITIAL_CUTOFF_DAYS', 'MAX_CONCURRENT_DOWNLOADS'):
        monkeypatch.delenv(name, raising=False)
    if value is None:
        monkeypatch.delenv('TELEGRAM_SESSION_NAME', raising=False)
    else:
        monkeypatch.setenv('TELEGRAM_SESSION_NAME', value)
    opened = str(collector_settings.load_config().telegram_session_path)
    if not opened.endswith(checks.SESSION_EXTENSION):
        opened += checks.SESSION_EXTENSION
    assert checks.session_file() == Path(opened)


def test_the_default_analysis_model_is_the_analysis_features():
    assert checks.DEFAULT_ANALYSIS_MODEL == analysis_settings.DEFAULT_MODEL


@pytest.mark.parametrize('value', [None, '', '   ', '~/desk/favorites.json', '  ~/desk/favorites.json\t',
                                   'data/favorites.json', ' data/favorites.json ', '/data/favorites/favorites.json'])
def test_the_favorites_file_is_the_companies_features(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('FAVORITES_PATH', raising=False)
    else:
        monkeypatch.setenv('FAVORITES_PATH', value)
    assert checks.favorites_path() == companies_settings.favorites_path()
    assert checks.FAVORITES_HOME_FILE == (companies_settings.HOME_FOLDER, companies_settings.FILE_NAME)


def test_the_codex_lookup_is_the_llm_clients(clean_env, monkeypatch):
    found = {'codex': 'C:/npm/codex.cmd', 'D:/tools/codex.exe': 'D:/tools/codex.exe'}
    clean_env.which.update(found)
    monkeypatch.setattr(shutil, 'which', lambda name: found.get(name))   # what core.llm looks with
    assert checks.codex_path() == llm._codex_bin() == 'C:/npm/codex.cmd'
    monkeypatch.setenv('CODEX_BIN', 'D:/tools/codex.exe')
    assert checks.codex_path() == llm._codex_bin() == 'D:/tools/codex.exe'
