"""web.app's origin check on writes: origins that are not origins.

- A write whose ``Origin`` header cannot even be read as an origin (``http://[``, ``http://[::1``,
  ``http://[bad]:8520``: Python's URL parser raises on them) is the usual 403 ``허용되지 않은
  요청입니다.`` — never an error answer, never a traceback in the log.
- A write with an empty ``Origin:`` header is 403 too: it names no page this server made. Only a
  write with no ``Origin`` header at all (a script or curl on this PC) is let through as before.
- The same on the app without arguments, on one with added origins, and behind the login.
- The app's own pages are compared scheme, host and port (``access.origin_key``), each as
  ``http`` or ``https``: a browser leaves the default port out (``http://localhost`` on
  ``WEB_PORT=80``), and ``ftp://``, ``javascript://`` or a path never match. The frontend dev
  server's pages (5173) are own pages only while there is no login.
"""
from __future__ import annotations

import base64
import logging

import pytest
from fastapi.testclient import TestClient

from research_desk.web import access
from research_desk.web import app as app_module
from research_desk.web import settings as web_settings
from research_desk.web.app import create_app

from .fakes import FORBIDDEN, UNDO_UNKNOWN

UNDO = '/api/review/undo/unknown'
PASSWORD = 'correct horse battery'
WEB_LOGGER = 'research_desk.web.app'
MALFORMED = ['http://[', 'http://[::1', 'http://[bad]:8520', 'https://[', 'http://[::1]x:8520',
             'http://[127.0.0.1]:8520', '[', 'http://]']


@pytest.fixture(scope='module')
def kim_hash() -> access.PasswordHash:
    return access.parse_hash(access.hash_password(PASSWORD))


@pytest.fixture
def no_pause(monkeypatch):
    async def pause(seconds):
        pass

    monkeypatch.setattr(app_module, '_pause_after_failure', pause)


def credentials() -> dict:
    return {'Authorization': 'Basic ' + base64.b64encode(f'kim:{PASSWORD}'.encode()).decode()}


def apps(dist, kim_hash) -> dict:
    return {
        'no arguments': (create_app(dist=dist), {}),
        'added origin': (create_app(dist=dist, added_origins={access.origin_key('https://desk.example.com')}), {}),
        'login': (create_app(dist=dist, users={'kim': kim_hash}), credentials()),
    }


@pytest.mark.parametrize('origin', MALFORMED)
@pytest.mark.parametrize('which', ['no arguments', 'added origin', 'login'])
def test_a_malformed_origin_is_403_not_an_error(dist, kim_hash, no_pause, caplog, origin, which):
    app, headers = apps(dist, kim_hash)[which]
    with caplog.at_level(logging.INFO, logger=WEB_LOGGER), \
            TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(UNDO, headers=headers | {'origin': origin})
    assert (response.status_code, response.json()) == (403, FORBIDDEN)
    assert not [record for record in caplog.records if record.name == WEB_LOGGER]


async def raw_write(app, origin_headers: list) -> tuple[int, bytes]:
    """(status, body) of a POST to the undo address with exactly these ``Origin`` headers."""
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
             'scheme': 'http', 'path': UNDO, 'raw_path': UNDO.encode(), 'query_string': b'',
             'root_path': '', 'headers': [(b'host', b'127.0.0.1:8520')] + origin_headers,
             'client': ('127.0.0.1', 50000), 'server': ('127.0.0.1', 8520)}
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    start = next(message for message in sent if message['type'] == 'http.response.start')
    return start['status'], b''.join(message.get('body', b'') for message in sent
                                     if message['type'] == 'http.response.body')


@pytest.mark.parametrize('value', [b'', b' '])
async def test_an_empty_origin_header_is_403(dist, value):
    status, body = await raw_write(create_app(dist=dist), [(b'origin', value)])
    assert (status, body) == (403, '{"detail":"허용되지 않은 요청입니다."}'.encode())


async def test_no_origin_header_at_all_is_still_let_through(dist):
    status, body = await raw_write(create_app(dist=dist), [])
    assert status == 409 and body.decode() == '{"detail":"되돌릴 작업이 없거나 서버가 재시작되었습니다."}'


def test_the_own_pages_still_write(dist):
    with TestClient(create_app(dist=dist)) as client:
        assert client.post(UNDO, headers={'origin': 'http://127.0.0.1:8520'}).json() == UNDO_UNKNOWN


# ── the app's own pages, compared scheme, host and port ──────────────────────

def settings_app(dist, **given):
    """The app the ``web`` command makes from these web settings."""
    return create_app(dist=dist, **web_settings.build(**given).app_options())


@pytest.mark.parametrize('port,origins', [
    (80, ['http://127.0.0.1', 'http://localhost', 'http://[::1]', 'http://127.0.0.1:80', 'HTTP://LOCALHOST']),
    (443, ['https://127.0.0.1', 'https://localhost', 'https://[::1]', 'http://localhost:443',
           'https://localhost:443']),
])
def test_on_a_default_port_the_own_pages_write(dist, port, origins):
    """A browser leaves the default port (http 80, https 443) out of ``Origin``."""
    with TestClient(settings_app(dist, port=port)) as client:
        for origin in origins:
            assert client.post(UNDO, headers={'origin': origin}).json() == UNDO_UNKNOWN, origin
        for origin in ('https://localhost', 'http://localhost:8520') if port == 80 else ('http://localhost',):
            assert client.post(UNDO, headers={'origin': origin}).json() == FORBIDDEN, origin


NOT_A_WEB_ORIGIN = ['ftp://127.0.0.1:8520', 'javascript://127.0.0.1:8520/evil?x=1#y', 'ws://127.0.0.1:8520',
                    'file://127.0.0.1:8520', 'chrome-extension://127.0.0.1:8520', 'http://127.0.0.1:8520/app',
                    'http://127.0.0.1:8520?x', 'http://kim@127.0.0.1:8520', '127.0.0.1:8520', '//127.0.0.1:8520']


@pytest.mark.parametrize('origin', NOT_A_WEB_ORIGIN)
def test_another_scheme_or_more_than_an_origin_is_not_an_own_page(dist, origin):
    for app in (create_app(dist=dist), settings_app(dist)):
        with TestClient(app) as client:
            assert client.post(UNDO, headers={'origin': origin}).json() == FORBIDDEN


@pytest.mark.parametrize('origin', ['http://127.0.0.1:8520', 'https://127.0.0.1:8520', 'http://localhost:8520',
                                    'http://127.0.0.1:5173', 'http://localhost:5173', 'https://localhost:5173',
                                    'http://127.0.0.1:8520/'])
def test_the_own_pages_still_write_over_http_or_https(dist, origin):
    with TestClient(create_app(dist=dist)) as client:
        assert client.post(UNDO, headers={'origin': origin}).json() == UNDO_UNKNOWN


def test_with_the_login_the_dev_server_may_not_write(dist, kim_hash, no_pause):
    entry = f'kim:{access.hash_password(PASSWORD)}'
    app = settings_app(dist, auth_users=entry, allowed_hosts='desk.example.com',
                       allowed_origins='https://desk.example.com')
    with TestClient(app) as client:
        for origin in ('http://localhost:5173', 'http://127.0.0.1:5173', 'https://127.0.0.1:5173'):
            assert client.post(UNDO, headers=credentials() | {'origin': origin}).json() == FORBIDDEN, origin
        for origin in ('http://127.0.0.1:8520', 'http://[::1]:8520', 'https://desk.example.com'):
            assert client.post(UNDO, headers=credentials() | {'origin': origin}).json() == UNDO_UNKNOWN, origin


def test_without_the_login_the_dev_server_still_writes(dist):
    with TestClient(settings_app(dist)) as client:
        for origin in ('http://localhost:5173', 'http://127.0.0.1:5173'):
            assert client.post(UNDO, headers={'origin': origin}).json() == UNDO_UNKNOWN


@pytest.mark.parametrize('own', [('localhost',), ('[::1]',), ('http://localhost:8520',), ('localhost:8520/x',)])
def test_an_own_origin_that_is_not_host_port_is_refused_when_the_app_is_made(dist, own):
    with pytest.raises(ValueError):
        create_app(dist=dist, own_origins=own)
