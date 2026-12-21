"""web.app's host check (``HostCheck``) and the app ``create_app()`` makes without arguments.

- ``HostCheck`` answers as Starlette's ``TrustedHostMiddleware`` did on the old host list, for
  every ``Host`` header tried here (status, body and headers, byte for byte): the old check is the
  reference, run side by side.
- It also reads an IPv6 host in brackets: ``[::1]:8520`` is the host ``[::1]``, let in only when
  the list has it (the ``web`` command adds it; ``create_app()`` does not).
- ``create_app()`` without arguments: the old hosts, the old origins on 8520 and 5173, no login —
  whatever ``WEB_*`` setting is in the environment (making the app reads none).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse

from research_desk.web import access
from research_desk.web.app import ALLOWED_HOSTS, BasicLogin, HostCheck, create_app, host_name

from .fakes import FORBIDDEN, INDEX_HTML, UNDO_UNKNOWN

UNDO = '/api/review/undo/unknown'
HOSTS = ['127.0.0.1', '127.0.0.1:8520', 'localhost', 'localhost:5173', 'testserver', 'testserver:80',
         'LOCALHOST', 'Localhost:8520', 'example.com', 'example.com:80', '', ':8520', '127.0.0.1.evil.com',
         'localhost.', 'www.localhost', '127.0.0.1:abc', '127.0.0.1:8520:1', '[::1]', '[::1]:8520', '[',
         '[::1', '[::1]x', ' 127.0.0.1', '127.0.0.2', '0.0.0.0', 'testserver.', None]


async def inner(scope, receive, send):
    await PlainTextResponse('inside')(scope, receive, send)


async def answer(app, host) -> tuple:
    """(status, headers, body) of one GET / with this ``Host`` header (None: no header)."""
    headers = [] if host is None else [(b'host', host.encode('latin-1'))]
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'GET',
             'scheme': 'http', 'path': '/', 'raw_path': b'/', 'query_string': b'', 'root_path': '',
             'headers': headers, 'client': ('127.0.0.1', 50000), 'server': ('127.0.0.1', 8520)}
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    start = next(message for message in sent if message['type'] == 'http.response.start')
    body = b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body')
    return start['status'], start['headers'], body


@pytest.mark.parametrize('host', HOSTS)
async def test_it_answers_as_the_old_host_check_did(host):
    old = TrustedHostMiddleware(inner, allowed_hosts=ALLOWED_HOSTS)
    new = HostCheck(inner, allowed_hosts=ALLOWED_HOSTS)
    assert await answer(new, host) == await answer(old, host)


@pytest.mark.parametrize('host', HOSTS)
async def test_it_answers_as_the_old_host_check_on_a_list_with_an_added_name(host):
    allowed = ALLOWED_HOSTS + ['desk.example.com']
    old = TrustedHostMiddleware(inner, allowed_hosts=allowed)
    new = HostCheck(inner, allowed_hosts=allowed)
    assert await answer(new, host) == await answer(old, host)
    for added in ('desk.example.com', 'desk.example.com:443'):
        assert await answer(new, added) == await answer(old, added)
        assert (await answer(new, added))[0] == 200


async def test_the_old_answer_for_another_host_is_400_invalid_host_header():
    status, headers, body = await answer(HostCheck(inner, allowed_hosts=ALLOWED_HOSTS), 'example.com')
    assert (status, body) == (400, b'Invalid host header')
    assert (b'content-type', b'text/plain; charset=utf-8') in headers


@pytest.mark.parametrize('header,host', [
    ('127.0.0.1', '127.0.0.1'), ('127.0.0.1:8520', '127.0.0.1'), ('[::1]', '[::1]'),
    ('[::1]:8520', '[::1]'), ('[2001:db8::1]:443', '[2001:db8::1]'), ('[::1', '[::1'),
    ('[::1]x', '[::1]x'), ('[::1]:', '[::1]'), ('', ''),
])
def test_host_names(header, host):
    assert host_name(header) == host


async def test_an_ipv6_host_in_brackets_is_let_in_when_listed():
    check = HostCheck(inner, allowed_hosts=ALLOWED_HOSTS + ['[::1]'])
    for host in ('[::1]', '[::1]:8520'):
        assert (await answer(check, host))[0] == 200
    for host in ('[::2]:8520', '[::1', '[::1]x', '::1'):
        assert (await answer(check, host))[0] == 400


async def test_other_scopes_pass_through():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope['type'])

    await HostCheck(app, allowed_hosts=[])({'type': 'lifespan'}, None, None)
    assert seen == ['lifespan']


# ── create_app() without arguments ───────────────────────────────────────────

WEB_SETTINGS = {'WEB_HOST': '0.0.0.0', 'WEB_PORT': '9000', 'WEB_ALLOWED_HOSTS': 'desk.example.com',
                'WEB_ALLOWED_ORIGINS': 'https://desk.example.com', 'WEB_AUTH_USERS': 'junk'}


def test_create_app_without_arguments_is_the_old_app_whatever_the_settings(dist, monkeypatch):
    for name, value in WEB_SETTINGS.items():
        monkeypatch.setenv(name, value)
    app = create_app(dist=dist)
    assert [middleware.cls for middleware in app.user_middleware][-1] is HostCheck
    assert not [middleware for middleware in app.user_middleware if middleware.cls is BasicLogin]
    with TestClient(app) as client:
        assert client.get('/').content == INDEX_HTML
        for host in ('127.0.0.1:8520', 'localhost', 'testserver'):
            assert client.get('/api/health', headers={'host': host}).status_code == 200
        for host in ('desk.example.com', '[::1]:8520', '[::1]:9000', '0.0.0.0'):
            response = client.get('/api/health', headers={'host': host})
            assert (response.status_code, response.text) == (400, 'Invalid host header')
        for origin in ('http://127.0.0.1:8520', 'http://localhost:8520', 'http://127.0.0.1:5173',
                       'https://localhost:5173'):
            assert client.post(UNDO, headers={'origin': origin}).json() == UNDO_UNKNOWN
        for origin in ('https://desk.example.com', 'http://127.0.0.1:9000', 'http://[::1]:8520', 'null'):
            assert client.post(UNDO, headers={'origin': origin}).json() == FORBIDDEN


def test_the_lists_the_web_command_passes_replace_the_old_ones(dist):
    app = create_app(dist=dist, allowed_hosts=('127.0.0.1', 'testserver', '[::1]', 'desk.example.com'),
                     own_origins=('127.0.0.1:9000', '[::1]:9000'),
                     added_origins={access.origin_key('https://desk.example.com')})
    with TestClient(app) as client:
        for host in ('[::1]:9000', 'desk.example.com', '127.0.0.1'):
            assert client.get('/api/health', headers={'host': host}).status_code == 200
        assert client.get('/api/health', headers={'host': 'localhost'}).status_code == 400
        for origin in ('http://127.0.0.1:9000', 'http://[::1]:9000', 'https://desk.example.com'):
            assert client.post(UNDO, headers={'origin': origin}).json() == UNDO_UNKNOWN
        for origin in ('http://127.0.0.1:8520', 'http://localhost:5173', 'http://desk.example.com'):
            assert client.post(UNDO, headers={'origin': origin}).json() == FORBIDDEN
