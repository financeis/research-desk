"""web.settings and the ``web`` command's start: where it listens and who may come in.

- Defaults: ``127.0.0.1:8520``, the old hosts plus ``[::1]``, the own pages on the real port (with
  ``[::1]``) plus the dev server's, nothing added, no login. An empty value counts as unset.
- Closed by default: without ``WEB_AUTH_USERS``, a ``WEB_HOST`` that is not loopback, an added
  host or an added origin refuses (one Korean line on stderr, 4, nothing served, uvicorn never
  called — and, in a fresh process, neither uvicorn, FastAPI, Starlette nor the app module
  loaded); with users the same settings start, with the login on.
- Every entry is checked: a malformed, duplicate or weak-parameter user entry refuses (position
  named, no hash shown); ``*`` refused in hosts and origins; empty items refused; hosts and
  origins of the wrong shape refused; ``WEB_PORT`` not a whole number from 1 to 65535 is a Python
  error (ValueError).
- ``serve()`` reads them after ``.env``, prints the real address, passes host and port to uvicorn
  and the lists to ``create_app``; with the login on it sends the audit lines to stderr; it warns
  about a bind to every address and about plain-http added origins.
"""
from __future__ import annotations

import argparse
import importlib
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

import research_desk
from research_desk.web import access
from research_desk.web import app as app_module
from research_desk.web import server
from research_desk.web import settings as web_settings
from research_desk.web.app import BasicLogin
from research_desk.web.server import register, serve
from research_desk.web.settings import WebSettingsError, build

from .fakes import FORBIDDEN, UNDO_UNKNOWN

REPOSITORY = Path(research_desk.__file__).resolve().parent.parent

PASSWORD = 'correct horse battery'
UNDO = '/api/review/undo/unknown'
NOT_STARTED = '웹 서버를 켜지 않았습니다. 이유: '
CLOSED_TAIL = ('python -m research_desk web --hash-password <이름>으로 사용자를 만들어 WEB_AUTH_USERS에 넣거나, '
               '그 설정을 지우세요')


@pytest.fixture(scope='module')
def kim_entry() -> str:
    return f'kim:{access.hash_password(PASSWORD)}'


@pytest.fixture(autouse=True)
def audit_logger_put_back():
    """``serve`` with the login on gives the audit logger a stderr handler: taken off afterwards."""
    audit = logging.getLogger(app_module.AUDIT_LOGGER)
    handlers, level = list(audit.handlers), audit.level
    yield
    audit.handlers[:] = handlers
    audit.setLevel(level)


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='research_desk')
    register(parser.add_subparsers(dest='command', required=True))
    return parser.parse_args(argv)


@pytest.fixture
def served(monkeypatch, capsys, tmp_path) -> list:
    """``uvicorn.run`` replaced: each call is kept with what had been printed before it."""
    monkeypatch.setattr(app_module, 'DEFAULT_DIST', tmp_path / 'no-dist')
    calls = []

    def run(app, **options):
        calls.append((app, options, capsys.readouterr()))

    monkeypatch.setattr(uvicorn, 'run', run)
    return calls


def set_env(monkeypatch, **values):
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def basic(name: str, password: str) -> dict:
    import base64
    return {'Authorization': 'Basic ' + base64.b64encode(f'{name}:{password}'.encode()).decode()}


# ── build ────────────────────────────────────────────────────────────────────

def test_the_defaults():
    chosen = build()
    assert (chosen.host, chosen.port, chosen.login, chosen.users) == ('127.0.0.1', 8520, False, {})
    assert chosen.allowed_hosts == ('127.0.0.1', 'localhost', 'testserver', '[::1]')
    assert chosen.own_origins == ('127.0.0.1:8520', 'localhost:8520', '[::1]:8520', '127.0.0.1:5173',
                                  'localhost:5173')
    assert chosen.added_origins == frozenset()
    assert chosen.address == 'http://127.0.0.1:8520'


def test_the_own_pages_follow_the_real_port():
    assert build(port=9000).own_origins == ('127.0.0.1:9000', 'localhost:9000', '[::1]:9000',
                                            '127.0.0.1:5173', 'localhost:5173')
    assert build(port=5173).own_origins == ('127.0.0.1:5173', 'localhost:5173', '[::1]:5173')


def test_with_the_login_the_dev_server_is_not_an_own_page(kim_entry):
    """The frontend dev server (5173) is a developer's page on this PC: never with a login on."""
    assert build(auth_users=kim_entry).own_origins == ('127.0.0.1:8520', 'localhost:8520', '[::1]:8520')
    assert build(port=9000, host='0.0.0.0', auth_users=kim_entry).own_origins == (
        '127.0.0.1:9000', 'localhost:9000', '[::1]:9000')


@pytest.mark.parametrize('host,address', [
    ('127.0.0.1', 'http://127.0.0.1:8520'), ('localhost', 'http://localhost:8520'),
    ('::1', 'http://[::1]:8520'),
])
def test_loopback_binds_start_without_users(host, address):
    chosen = build(host=host)
    assert (chosen.login, chosen.address) == (False, address)


OUTSIDE = {
    'a non-loopback bind': ({'host': '0.0.0.0'}, 'WEB_HOST가 루프백 주소가 아님'),
    'a LAN address': ({'host': '192.168.0.10'}, 'WEB_HOST가 루프백 주소가 아님'),
    'every IPv6 address': ({'host': '::'}, 'WEB_HOST가 루프백 주소가 아님'),
    'loopback + an added host': ({'allowed_hosts': 'desk.example.com'}, 'WEB_ALLOWED_HOSTS가 있음'),
    'loopback + an added origin': ({'allowed_origins': 'https://desk.example.com'}, 'WEB_ALLOWED_ORIGINS가 있음'),
}


@pytest.mark.parametrize('given,why', OUTSIDE.values(), ids=OUTSIDE.keys())
def test_open_to_the_outside_without_users_refuses(given, why):
    with pytest.raises(WebSettingsError) as excinfo:
        build(**given)
    reason = str(excinfo.value)
    assert reason.startswith(f'로그인 사용자(WEB_AUTH_USERS) 없이 바깥에서 열 수 있게 설정했습니다({why}). ')
    assert reason.endswith(CLOSED_TAIL)


@pytest.mark.parametrize('given,why', OUTSIDE.values(), ids=OUTSIDE.keys())
def test_open_to_the_outside_with_users_starts_with_the_login(given, why, kim_entry):
    chosen = build(**given, auth_users=kim_entry)
    assert chosen.login and list(chosen.users) == ['kim']


def test_every_reason_is_named():
    with pytest.raises(WebSettingsError) as excinfo:
        build(host='0.0.0.0', allowed_hosts='desk.example.com', allowed_origins='https://desk.example.com')
    assert '(WEB_HOST가 루프백 주소가 아님, WEB_ALLOWED_HOSTS가 있음, WEB_ALLOWED_ORIGINS가 있음)' in str(excinfo.value)


def test_wildcard_binds_show_the_loopback_address(kim_entry):
    assert build(host='0.0.0.0', auth_users=kim_entry).address == 'http://127.0.0.1:8520'
    assert build(host='::', auth_users=kim_entry).address == 'http://[::1]:8520'
    for every in ('0:0:0:0:0:0:0:0', '::0', '0::', '0000::'):   # any spelling of the IPv6 one
        assert build(host=every, auth_users=kim_entry).address == 'http://[::1]:8520', every
    assert build(host='192.168.0.10', auth_users=kim_entry, port=9000).address == 'http://192.168.0.10:9000'


def test_added_hosts_and_origins(kim_entry):
    chosen = build(allowed_hosts=' Desk.Example.com , [::1], 10.0.0.5,desk.example.com',
                   allowed_origins='https://desk.example.com, https://desk.example.com:443,http://10.0.0.5:8080',
                   auth_users=kim_entry)
    assert chosen.allowed_hosts == ('127.0.0.1', 'localhost', 'testserver', '[::1]', 'desk.example.com',
                                    '10.0.0.5')
    assert chosen.added_origins == {('https', 'desk.example.com', 443), ('http', '10.0.0.5', 8080)}
    assert chosen.plain_http_origins == ['http://10.0.0.5:8080']


def test_plain_http_origins_on_this_pc_are_not_shown(kim_entry):
    chosen = build(allowed_origins='http://localhost:3000,http://desk.example.com', auth_users=kim_entry)
    assert chosen.plain_http_origins == ['http://desk.example.com']


def parameters(entry: str, prefix: str) -> str:
    name, _, stored = entry.partition(':')
    return f'{name}:{stored.replace("scrypt.16384.8.1.", prefix, 1)}'


def test_every_user_entry_is_checked(kim_entry):
    stored = kim_entry.partition(':')[2]
    bad = {
        'kim': '1번째 항목이 \'이름:해시\' 모양이 아닙니다',
        f'{kim_entry},': '2번째 항목이 비어 있습니다',
        f'{kim_entry},kim:{stored}': '2번째 항목의 이름이 1번째 항목과 같습니다',
        f'kim lee:{stored}': '1번째 항목의 이름은',
        f'kim:{stored[:-2]}': '1번째 항목의 해시가 web --hash-password로 만든 모양',
        parameters(kim_entry, 'scrypt.1024.8.1.'): '해시의 매개변수가 정해진 값(scrypt.16384.8.1)과 다릅니다',
        parameters(kim_entry, 'scrypt.16384.1.1.'): '해시의 매개변수가 정해진 값',
        parameters(kim_entry, 'scrypt.16384.8.2.'): '해시의 매개변수가 정해진 값',
        f'kim:$scrypt${stored}': '해시가 web --hash-password로 만든 모양',
    }
    for raw, reason in bad.items():
        with pytest.raises(WebSettingsError) as excinfo:
            build(auth_users=raw)
        assert reason in str(excinfo.value), raw
        assert 'WEB_AUTH_USERS' in str(excinfo.value)
        assert stored[-64:] not in str(excinfo.value)   # no hash in the reason


@pytest.mark.parametrize('raw', ['*', 'desk.example.com,*', '*.example.com'])
def test_a_star_in_the_hosts_is_refused(raw, kim_entry):
    with pytest.raises(WebSettingsError) as excinfo:
        build(allowed_hosts=raw, auth_users=kim_entry)
    assert str(excinfo.value) == 'WEB_ALLOWED_HOSTS에 *(모든 호스트 허용)는 쓸 수 없습니다'


@pytest.mark.parametrize('raw', ['*', 'https://*.example.com'])
def test_a_star_in_the_origins_is_refused(raw, kim_entry):
    with pytest.raises(WebSettingsError) as excinfo:
        build(allowed_origins=raw, auth_users=kim_entry)
    assert str(excinfo.value) == 'WEB_ALLOWED_ORIGINS에 *(모든 출처 허용)는 쓸 수 없습니다'


@pytest.mark.parametrize('raw,position', [
    ('https://desk.example.com', 1), ('desk.example.com:443', 1), ('desk.example.com/app', 1),
    ('a.example.com,desk example.com', 2), ('::1', 1), ('[::1', 1), ('[desk]', 1), ('desk.example.com.', 1),
    ('-desk.example.com', 1), ('데스크.example.com', 1), ('[::1%eth0]', 1), ('a.example.com,[fe80::1%25eth0]', 2),
])
def test_hosts_of_the_wrong_shape_are_refused(raw, position, kim_entry):
    with pytest.raises(WebSettingsError) as excinfo:
        build(allowed_hosts=raw, auth_users=kim_entry)
    assert str(excinfo.value).startswith(f'WEB_ALLOWED_HOSTS의 {position}번째 항목은 호스트 이름이나 IP 주소 하나여야')


@pytest.mark.parametrize('raw', ['desk.example.com', 'https://desk.example.com/app', 'null',
                                 'ftp://desk.example.com', 'https://kim@desk.example.com',
                                 'https://desk.example.com:0', 'https://desk example.com', 'https://desk.example.com:',
                                 'https://desk.example.com?', 'https://desk.example.com#', 'https://desk.example.com.',
                                 'https://[::1%25lo0]:443'])
def test_origins_of_the_wrong_shape_are_refused(raw, kim_entry):
    with pytest.raises(WebSettingsError) as excinfo:
        build(allowed_origins=raw, auth_users=kim_entry)
    assert str(excinfo.value).startswith('WEB_ALLOWED_ORIGINS의 1번째 항목은 https://호스트[:포트] 모양')


@pytest.mark.parametrize('name,raw', [('WEB_ALLOWED_HOSTS', 'a.example.com,,b.example.com'),
                                      ('WEB_ALLOWED_ORIGINS', 'https://a.example.com, ,https://b.example.com')])
def test_an_empty_item_is_refused(name, raw, kim_entry):
    keyword = 'allowed_hosts' if name == 'WEB_ALLOWED_HOSTS' else 'allowed_origins'
    with pytest.raises(WebSettingsError) as excinfo:
        build(**{keyword: raw}, auth_users=kim_entry)
    assert str(excinfo.value) == f'{name}의 2번째 항목이 비어 있습니다(쉼표를 확인하세요)'


@pytest.mark.parametrize('host', ['http://0.0.0.0', '0.0.0.0:8520', '[::1]', '127.0.0.1 ', 'desk/example',
                                  '::g', '', '::1%eth0', 'fe80::1%25eth0', '::%1'])
def test_a_bind_of_the_wrong_shape_is_refused(host, kim_entry):
    with pytest.raises(WebSettingsError) as excinfo:
        build(host=host, auth_users=kim_entry)
    assert str(excinfo.value).startswith('WEB_HOST는 묶을 주소 하나여야 합니다')


# ── read ─────────────────────────────────────────────────────────────────────

def test_read_reads_the_environment(monkeypatch, kim_entry):
    set_env(monkeypatch, WEB_HOST='0.0.0.0', WEB_PORT=' 9000 ', WEB_ALLOWED_HOSTS='desk.example.com',
            WEB_ALLOWED_ORIGINS='https://desk.example.com', WEB_AUTH_USERS=f' {kim_entry} ')
    chosen = web_settings.read()
    assert (chosen.host, chosen.port, chosen.login) == ('0.0.0.0', 9000, True)
    assert 'desk.example.com' in chosen.allowed_hosts
    assert chosen.added_origins == {('https', 'desk.example.com', 443)}


def test_empty_values_count_as_unset(monkeypatch):
    set_env(monkeypatch, WEB_HOST='', WEB_PORT='  ', WEB_ALLOWED_HOSTS='', WEB_ALLOWED_ORIGINS=' ',
            WEB_AUTH_USERS='')
    assert web_settings.read() == build()


@pytest.mark.parametrize('raw', ['abc', '0', '65536', '-1', '80.5', '1_000', '٣٠٠٠'])
def test_a_bad_port_is_a_python_error(monkeypatch, raw):
    monkeypatch.setenv('WEB_PORT', raw)
    with pytest.raises(ValueError) as excinfo:
        web_settings.read()
    assert str(excinfo.value).startswith('WEB_PORT must be')


def test_importing_reads_nothing(monkeypatch):
    monkeypatch.setenv('WEB_PORT', 'not a port')
    monkeypatch.setenv('WEB_AUTH_USERS', 'junk')
    importlib.reload(web_settings)


# ── serve ────────────────────────────────────────────────────────────────────

def test_serve_listens_where_the_settings_say(served, monkeypatch):
    set_env(monkeypatch, WEB_PORT='9000')
    assert serve(parse(['web', '--view', 'market'])) == 0
    [(app, options, (out, err))] = served
    assert out == 'Research Desk: http://127.0.0.1:9000/?view=market\n'
    assert err == ''
    assert options == {'host': '127.0.0.1', 'port': 9000, 'proxy_headers': False}
    assert not [middleware for middleware in app.user_middleware if middleware.cls is BasicLogin]
    with TestClient(app) as client:
        assert client.get('/api/health', headers={'host': '[::1]:9000'}).status_code == 200
        assert client.post(UNDO, headers={'origin': 'http://[::1]:9000'}).json() == UNDO_UNKNOWN
        assert client.post(UNDO, headers={'origin': 'http://127.0.0.1:9000'}).json() == UNDO_UNKNOWN
        assert client.post(UNDO, headers={'origin': 'http://127.0.0.1:8520'}).json() == FORBIDDEN


@pytest.mark.parametrize('values', [
    {'WEB_HOST': '0.0.0.0'},
    {'WEB_ALLOWED_HOSTS': 'desk.example.com'},
    {'WEB_ALLOWED_ORIGINS': 'https://desk.example.com'},
    {'WEB_AUTH_USERS': 'kim'},
    {'WEB_ALLOWED_HOSTS': '*'},
], ids=['bind', 'host', 'origin', 'bad user', 'star'])
def test_serve_refuses_with_one_line_and_4(served, monkeypatch, capsys, values):
    set_env(monkeypatch, **values)
    assert serve(parse(['web'])) == 4
    assert served == []   # uvicorn never called
    out, err = capsys.readouterr()
    assert out == ''
    assert err.startswith(NOT_STARTED) and err.endswith('\n') and err.count('\n') == 1


def test_serve_refuses_before_loading_the_server(served, monkeypatch, capsys):
    """The refusal comes before uvicorn or the app is used: create_app is never called."""
    monkeypatch.setattr(app_module, 'create_app', lambda *a, **k: pytest.fail('no app on a refusal'))
    set_env(monkeypatch, WEB_HOST='0.0.0.0')
    assert serve(parse(['web'])) == 4


REFUSING = """
import sys
from research_desk.core import settings
settings.ENV_FILE_ENABLED = False   # never this PC's real .env
from research_desk.cli import main
code = main(['web'])
loaded = sorted(name for name in sys.modules
                if name.split('.')[0] in ('fastapi', 'uvicorn', 'starlette') or name == 'research_desk.web.app')
print('loaded:' + ','.join(loaded))
sys.exit(code)
"""


def test_in_a_fresh_process_a_refusal_loads_neither_uvicorn_nor_the_app(tmp_path):
    """This module imports uvicorn and the app itself, so only a fresh process shows what the
    refusal loads: moving ``import uvicorn`` or ``from .app import create_app`` above
    ``web_settings.read()`` fails here. The process reads no .env (switched off before the command
    runs), gets a hand-built environment and runs in an empty folder."""
    environment = {name: os.environ[name] for name in ('SYSTEMROOT', 'PATH', 'TEMP', 'TMP') if name in os.environ}
    environment.update(PYTHONIOENCODING='utf-8', PYTHONPATH=str(REPOSITORY), WEB_HOST='0.0.0.0')
    result = subprocess.run([sys.executable, '-c', REFUSING], cwd=tmp_path, env=environment, capture_output=True,
                            text=True, encoding='utf-8', timeout=300)
    assert result.returncode == 4, result.stderr
    assert result.stdout == 'loaded:\n'
    assert result.stderr.startswith(server.NOT_STARTED) and 'WEB_HOST가 루프백 주소가 아님' in result.stderr
    assert result.stderr.count('\n') == 1


def test_serve_with_users_starts_with_the_login(served, monkeypatch, kim_entry):
    set_env(monkeypatch, WEB_HOST='0.0.0.0', WEB_ALLOWED_HOSTS='desk.example.com',
            WEB_ALLOWED_ORIGINS='https://desk.example.com,http://desk.example.com:8080', WEB_AUTH_USERS=kim_entry)
    assert serve(parse(['web'])) == 0
    [(app, options, (out, err))] = served
    assert out == 'Research Desk: http://127.0.0.1:8520/?view=reports\n'
    assert options == {'host': '0.0.0.0', 'port': 8520, 'proxy_headers': False}
    lines = err.splitlines()
    assert lines[0] == server.LOGIN_ON.format(count=1)
    assert lines[1] == server.OPEN_BIND.format(host='0.0.0.0')
    assert lines[2] == server.PLAIN_HTTP_ORIGIN.format(origin='http://desk.example.com:8080')
    assert len(lines) == 3 and PASSWORD not in err and kim_entry.partition(':')[2] not in err
    assert [middleware.cls for middleware in app.user_middleware][0] is BasicLogin
    credentials = basic('kim', PASSWORD)
    with TestClient(app) as client:
        assert client.get('/api/health', headers={'host': 'desk.example.com'}).status_code == 200
        assert client.get('/api/health/x', headers={'host': 'desk.example.com'}).status_code == 401
        assert client.get('/', headers={'host': 'desk.example.com'}).status_code == 401
        assert client.get('/', headers={'host': 'desk.example.com'} | credentials).status_code == 503
        assert client.get('/', headers={'host': 'other.example.com'} | credentials).status_code == 400
        allowed = client.post(UNDO, headers={'origin': 'https://desk.example.com'} | credentials)
        refused = client.post(UNDO, headers={'origin': 'http://desk.example.com'} | credentials)
    assert allowed.json() == UNDO_UNKNOWN
    assert (refused.status_code, refused.json()) == (403, FORBIDDEN)


def test_serve_with_the_login_sends_the_audit_lines_to_stderr(served, monkeypatch, capsys, kim_entry):
    set_env(monkeypatch, WEB_AUTH_USERS=kim_entry)
    assert serve(parse(['web'])) == 0
    assert serve(parse(['web'])) == 0   # a second start adds no second handler
    audit = logging.getLogger(app_module.AUDIT_LOGGER)
    ours = [handler for handler in audit.handlers if getattr(handler, server.AUDIT_HANDLER, False)]
    assert len(ours) == 1 and audit.level == logging.INFO
    [(app, _, _), _] = served
    with TestClient(app) as client:
        client.post(UNDO, headers=basic('kim', PASSWORD))
    err = capsys.readouterr().err
    assert f'웹 쓰기 요청: kim POST {UNDO} 409' in err   # the answer's status at the end
    assert PASSWORD not in err and 'Basic ' not in err


def test_serve_without_users_sends_no_audit_lines(served):
    assert serve(parse(['web'])) == 0
    audit = logging.getLogger(app_module.AUDIT_LOGGER)
    assert not [handler for handler in audit.handlers if getattr(handler, server.AUDIT_HANDLER, False)]


def test_serve_reads_the_web_settings_from_dotenv(env_file, served, monkeypatch):
    env_file.write_text('WEB_PORT=9100\n', encoding='utf-8')
    assert serve(parse(['web'])) == 0
    [(_, options, (out, _))] = served
    assert options == {'host': '127.0.0.1', 'port': 9100, 'proxy_headers': False}
    assert out == 'Research Desk: http://127.0.0.1:9100/?view=reports\n'


def test_serve_with_a_bad_port_is_a_python_error(served, monkeypatch):
    monkeypatch.setenv('WEB_PORT', 'eighty')
    with pytest.raises(ValueError):
        serve(parse(['web']))
    assert served == []
