"""web.app's origin check on writes: origins that are not origins.

- A write whose ``Origin`` header cannot even be read as an origin (``http://[``, ``http://[::1``,
  ``http://[bad]:8520``: Python's URL parser raises on them) is the usual 403 ``허용되지 않은
  요청입니다.`` — never an error answer, never a traceback in the log.
- A write with an empty ``Origin:`` header is 403 too: it names no page this server made. Only a
  write with no ``Origin`` header at all (a script or curl on this PC) is let through as before.
- The same on the app without arguments, on one with added origins, and behind the login.
"""
from __future__ import annotations

import base64
import logging

import pytest
from fastapi.testclient import TestClient

from research_desk.web import access
from research_desk.web import app as app_module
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
