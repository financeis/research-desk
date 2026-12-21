"""web.app's login (HTTP Basic), on the assembled app made with ``users``.

- Without users (``create_app()`` or an empty mapping) there is no login at all: the app of the
  other web tests, untouched.
- With users every request but ``GET /api/health`` answers 401 ``{"detail": "인증이 필요합니다."}``
  with ``WWW-Authenticate: Basic realm="Research Desk", charset="UTF-8"`` until a known name and
  its password come — the screen (``/``), its files (``/assets``), ``/openapi.json`` and any other
  method on ``/api/health`` too. The login is the one door: only the lifespan and ``GET
  /api/health`` pass it untouched; a websocket is closed with 1008 (with or without a login, from
  any site), and nothing behind the login runs for it.
- A wrong password or an unknown name (checked against a random hash: the same scrypt work) is
  a 401 after the failure wait; no header at all (a browser's first request) or a header that is
  not Basic credentials — another scheme, bad base64, a header over 4096 bytes (refused before it
  is decoded), a password over 1024 bytes — is a 401 at once, without any check or wait.
- A login that passed is remembered: at most 64, the oldest forgotten first, under an HMAC of the
  name and password — another spelling of the same header is the same login, and no key holds the
  password or the header.
- scrypt runs on the login's own 4 threads, never on the event loop thread nor its default
  executor: at most 4 at once even when requests are cancelled mid-check (a check is counted
  until its thread is done with it); at most 16 more wait, and a login beyond that is 503 at once
  without a check; a remembered login still passes; the threads stop when the app stops, however
  its lifespan ends, or when the login is let go unstopped, and never keep a process from ending.
- The login runs before the origin and host checks: without credentials anything is 401, with
  them the old 403 / 400 answers come back.
- A request the browser marks ``Sec-Fetch-Site: cross-site`` or ``same-site`` (a sibling
  subdomain, another port of the same host) is 403 before the login (even with a right password,
  and without any check) unless it is a top-level move to a page (GET, mode ``navigate``,
  destination ``document`` or none) — an image, a frame, a fetch, a form of another page is
  refused; same-origin, ``none`` and no header are left to the login; ``/api/health`` stays
  open; without login nothing of this applies.
- Under the login every answer — the open health check, 401, 403, 400, 404, 503 — forbids
  another site's frame (``X-Frame-Options: SAMEORIGIN``, ``Content-Security-Policy:
  frame-ancestors 'self'``, once each); the screen's own PDF frame is same-origin. Without login
  no answer carries them.
- A logged-in request other than GET / HEAD / OPTIONS leaves one audit line with the name, the
  method and the path; a wrong password leaves one with the name; neither holds the password or
  the header.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import gc
import logging
import os
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path

import httpx
import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.responses import PlainTextResponse
from starlette.websockets import WebSocketDisconnect

import research_desk
from research_desk.features.companies import service as companies_service
from research_desk.web import access
from research_desk.web import app as app_module
from research_desk.web.app import BasicLogin, create_app

from .fakes import APP_JS, FORBIDDEN, INDEX_HTML, UNDO_UNKNOWN, FakeCompanies

PASSWORD = 'correct horse battery'
UNAUTHORIZED = {'detail': '인증이 필요합니다.'}
CHALLENGE = 'Basic realm="Research Desk", charset="UTF-8"'
UNDO = '/api/review/undo/unknown'
AUDIT = 'research_desk.web.audit'
REPOSITORY = Path(research_desk.__file__).resolve().parent.parent


def basic(name: str, password: str, scheme: str = 'Basic') -> dict:
    token = base64.b64encode(f'{name}:{password}'.encode('utf-8')).decode('ascii')
    return {'Authorization': f'{scheme} {token}'}


@pytest.fixture(scope='module')
def kim_hash() -> access.PasswordHash:
    return access.parse_hash(access.hash_password(PASSWORD))


@pytest.fixture
def users(kim_hash) -> dict:
    return {'kim': kim_hash}


@pytest.fixture
def pauses(monkeypatch) -> list:
    """The failure waits, recorded instead of slept."""
    waited = []

    async def pause(seconds):
        waited.append(seconds)

    monkeypatch.setattr(app_module, '_pause_after_failure', pause)
    return waited


@pytest.fixture
def checks(monkeypatch) -> list:
    """Every scrypt check: (password, stored hash), then the real check."""
    seen = []
    real = access.verify

    def verify(password, stored):
        seen.append((password, stored))
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    return seen


@pytest.fixture
def login_app(dist, users, pauses):
    app = create_app(dist=dist, users=users)
    yield app
    app.dependency_overrides.clear()


def login_layer(app) -> BasicLogin:
    """The app's BasicLogin, once its middleware stack is built (after a first request)."""
    layer = app.middleware_stack
    while layer is not None and not isinstance(layer, BasicLogin):
        layer = getattr(layer, 'app', None)
    assert layer is not None
    return layer


def audit_lines(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == AUDIT]


# ── no users, no login ───────────────────────────────────────────────────────

@pytest.mark.parametrize('users_given', [None, {}], ids=['no argument', 'empty'])
def test_without_users_there_is_no_login(dist, users_given):
    app = create_app(dist=dist, users=users_given) if users_given is not None else create_app(dist=dist)
    with TestClient(app) as client:
        assert client.get('/').content == INDEX_HTML
        assert (client.post(UNDO).status_code, client.post(UNDO).json()) == (409, UNDO_UNKNOWN)
    assert not [middleware for middleware in app.user_middleware if middleware.cls is BasicLogin]


# ── the 401 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('method,address', [
    ('GET', '/'), ('GET', '/assets/app.js'), ('GET', '/assets/missing.js'), ('GET', '/openapi.json'),
    ('GET', '/api/workspace'), ('GET', '/api/reports/1/pdf'), ('GET', '/api/review/1/pages/1'),
    ('POST', UNDO), ('PUT', '/api/favorites/016360'), ('DELETE', '/api/reports/1/analysis'),
    ('HEAD', '/'), ('GET', '/docs'), ('GET', '/api/health/'), ('GET', '/nowhere'),
])
def test_without_credentials_every_address_is_401_with_the_challenge(login_app, checks, pauses, method,
                                                                    address):
    with TestClient(login_app) as client:
        response = client.request(method, address)
    assert response.status_code == 401
    assert response.headers['www-authenticate'] == CHALLENGE
    if method != 'HEAD':
        assert response.json() == UNAUTHORIZED
        assert response.headers['content-type'] == 'application/json'
    assert checks == [] and pauses == []   # nothing was sent: no check, no wait


@pytest.mark.parametrize('headers', [{}, basic('kim', 'wrong password!!'), basic('nobody', PASSWORD),
                                     {'Authorization': 'Bearer abc'}])
def test_health_is_open_whatever_is_sent(login_app, checks, headers):
    with TestClient(login_app) as client:
        response = client.get('/api/health', headers=headers)
    assert (response.status_code, response.json()) == (200, {'status': 'ok'})
    assert checks == []


@pytest.mark.parametrize('method', ['POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'])
def test_only_get_of_health_is_open(login_app, checks, pauses, method):
    with TestClient(login_app) as client:
        refused = client.request(method, '/api/health')
        logged_in = client.request(method, '/api/health', headers=basic('kim', PASSWORD))
    assert refused.status_code == 401
    assert refused.headers['www-authenticate'] == CHALLENGE
    if method != 'HEAD':
        assert refused.json() == UNAUTHORIZED
    assert logged_in.status_code == 405   # then the old answer: /api/health has GET only


def test_a_write_to_health_from_another_site_is_refused_before_anything_runs(login_app, checks, caplog):
    """Without the login nothing behind it may run: not the origin check, whose malformed-origin
    error once answered an anonymous caller 503 with a traceback in the log."""
    with caplog.at_level(logging.INFO), TestClient(login_app, raise_server_exceptions=False) as client:
        cross_site = client.post('/api/health', headers={'Origin': 'http://[', 'Sec-Fetch-Site': 'cross-site'})
        anonymous = client.post('/api/health', headers={'Origin': 'http://['})
    assert (cross_site.status_code, cross_site.json()) == (403, FORBIDDEN)
    assert (anonymous.status_code, anonymous.json()) == (401, UNAUTHORIZED)
    assert checks == []
    assert not [record for record in caplog.records if record.name == 'research_desk.web.app']


def websocket_app(dist, users, reached: list):
    """A login app with a websocket address (the app has none: one may never open unlogged)."""
    app = create_app(dist=dist, users=users)

    @app.websocket('/ws-secret')
    async def secret(websocket: WebSocket):
        reached.append(websocket.url.path)
        await websocket.accept()
        await websocket.send_text('secret')
        await websocket.close()

    return app


@pytest.mark.parametrize('headers', [{}, basic('kim', PASSWORD),
                                     {'Origin': 'https://evil.com', 'Sec-Fetch-Site': 'cross-site'}],
                         ids=['nothing', 'logged in', 'another site'])
@pytest.mark.parametrize('address', ['/ws-secret', '/api/health', '/'])
def test_a_websocket_is_closed_with_1008_under_login(dist, users, checks, headers, address):
    reached = []
    app = websocket_app(dist, users, reached)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect(address, headers=headers):
                pass
    assert excinfo.value.code == 1008
    assert reached == [] and checks == []


def test_without_login_a_websocket_is_left_to_the_app(dist):
    reached = []
    app = create_app(dist=dist)

    @app.websocket('/ws-open')
    async def open_socket(websocket: WebSocket):
        reached.append(websocket.url.path)
        await websocket.accept()
        await websocket.send_text('local')
        await websocket.close()

    with TestClient(app) as client, client.websocket_connect('/ws-open') as websocket:
        assert websocket.receive_text() == 'local'
    assert reached == ['/ws-open']


async def test_the_login_lets_the_lifespan_through(dist, users):
    events = []
    app = create_app(dist=dist, users=users)
    app.router.on_startup.append(lambda: events.append('started'))
    app.router.on_shutdown.append(lambda: events.append('stopped'))
    async with serving(app) as client:
        assert (await client.get('/api/health')).status_code == 200
    assert events == ['started', 'stopped']


def test_the_right_password_opens_the_screen_its_files_and_the_api(login_app, checks):
    login_app.dependency_overrides[companies_service.get_service] = FakeCompanies
    credentials = basic('kim', PASSWORD)
    with TestClient(login_app) as client:
        index = client.get('/', headers=credentials)
        asset = client.get('/assets/app.js', headers=credentials)
        workspace = client.get('/api/workspace', headers=credentials)
        undo = client.post(UNDO, headers=credentials)
    assert (index.status_code, index.content) == (200, INDEX_HTML)
    assert index.headers['cache-control'] == 'no-cache'
    assert (asset.status_code, asset.content) == (200, APP_JS)
    assert workspace.json() == {'stocks': [], 'favorites': []}
    assert (undo.status_code, undo.json()) == (409, UNDO_UNKNOWN)
    assert len(checks) == 1   # checked once, then remembered


def test_a_wrong_password_is_401_after_the_wait_and_does_not_lock_the_user_out(login_app, checks, pauses,
                                                                              kim_hash):
    with TestClient(login_app) as client:
        wrong = client.get('/', headers=basic('kim', 'correct horse batterY'))
        right = client.get('/', headers=basic('kim', PASSWORD))
    assert (wrong.status_code, wrong.json()) == (401, UNAUTHORIZED)
    assert wrong.headers['www-authenticate'] == CHALLENGE
    assert right.status_code == 200
    assert checks == [('correct horse batterY', kim_hash), (PASSWORD, kim_hash)]
    assert pauses == [app_module.FAILED_LOGIN_DELAY_S]
    assert 0 < app_module.FAILED_LOGIN_DELAY_S <= 2


def test_an_unknown_name_takes_the_scrypt_path_too(login_app, checks, pauses, kim_hash):
    with TestClient(login_app) as client:
        response = client.get('/', headers=basic('nobody', PASSWORD))
    assert (response.status_code, response.json()) == (401, UNAUTHORIZED)
    [(password, stored)] = checks
    assert password == PASSWORD
    assert stored == login_layer(login_app)._unknown and stored != kim_hash
    assert pauses == [app_module.FAILED_LOGIN_DELAY_S]


def test_the_names_are_case_sensitive(login_app, checks):
    with TestClient(login_app) as client:
        assert client.get('/', headers=basic('KIM', PASSWORD)).status_code == 401
    assert [stored for _, stored in checks] == [login_layer(login_app)._unknown]


@pytest.mark.parametrize('header', ['Bearer abc', 'Basic !!!!', 'Basic a2lt', 'Digest kim',
                                    'Basic ' + base64.b64encode(b'kim:\xff').decode('ascii'),
                                    basic('kim', 'p' * 1025)['Authorization'],     # password over 1024 bytes
                                    basic('n' * 3100, PASSWORD)['Authorization'],  # header over 4096 bytes
                                    'Basic ' + 'A' * 5000],
                         ids=['bearer', 'bad base64', 'no colon', 'digest', 'not utf-8', 'long password',
                              'long header', 'long junk'])
def test_a_header_that_is_not_basic_credentials_is_401_at_once_without_a_check(login_app, checks, pauses,
                                                                             caplog, header):
    """Changed on purpose: such a header guesses no password, so it gets no failure wait (the
    wait was 1 s, and made a cheap header hold a connection for a second)."""
    with caplog.at_level(logging.INFO, logger=AUDIT), TestClient(login_app) as client:
        response = client.get('/', headers={'Authorization': header})
    assert (response.status_code, response.json()) == (401, UNAUTHORIZED)
    assert response.headers['www-authenticate'] == CHALLENGE
    assert checks == []
    assert pauses == []
    assert audit_lines(caplog) == []


def test_a_long_header_is_refused_before_any_work(login_app, checks, pauses, monkeypatch):
    def no_work(*args, **kwargs):
        raise AssertionError('no decoding or HMAC for a header over the bound')

    monkeypatch.setattr(access.base64, 'b64decode', no_work)
    monkeypatch.setattr(app_module.hmac, 'new', no_work)
    with TestClient(login_app) as client:
        response = client.get('/', headers={'Authorization': 'Basic ' + 'A' * 5000})
    assert response.status_code == 401
    assert checks == [] and pauses == []


def test_the_failure_wait_really_waits(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(app_module.asyncio, 'sleep', sleep)
    asyncio.run(app_module._pause_after_failure(1.0))
    asyncio.run(app_module._pause_after_failure(0))
    assert slept == [1.0]


# ── the memory of passed logins ──────────────────────────────────────────────

def test_another_spelling_of_the_same_login_is_one_check(login_app, checks):
    with TestClient(login_app) as client:
        for scheme in ('Basic', 'basic', 'BASIC'):
            assert client.get('/', headers=basic('kim', PASSWORD, scheme)).status_code == 200
        token = base64.b64encode(f'kim:{PASSWORD}'.encode()).decode()
        assert client.get('/', headers={'Authorization': f'  Basic   {token} '}).status_code == 200
    assert len(checks) == 1
    remembered = login_layer(login_app)._passed
    assert len(remembered) == 1
    [(key, name)] = remembered.items()
    assert name == 'kim' and isinstance(key, bytes) and len(key) == 32
    assert PASSWORD.encode() not in key and token.encode() not in key


def test_a_wrong_password_is_never_remembered(login_app, checks):
    with TestClient(login_app) as client:
        for _ in range(3):
            assert client.get('/', headers=basic('kim', 'wrong password!!')).status_code == 401
    assert len(checks) == 3
    assert len(login_layer(login_app)._passed) == 0


def test_the_memory_keeps_at_most_64_logins_the_oldest_forgotten_first(dist, pauses, monkeypatch):
    # 70 users; a stand-in check (the password is "pw-<salt byte>") instead of scrypt
    users = {f'user{i}': access.PasswordHash(salt=bytes([i]) * 16, key=bytes(32)) for i in range(70)}
    checked = []

    def verify(password, stored):
        checked.append(password)
        return password == f'pw-{stored.salt[0]}'

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    assert app_module.LOGIN_CACHE_SIZE == 64
    with TestClient(app) as client:
        for i in range(70):
            assert client.get('/', headers=basic(f'user{i}', f'pw-{i}')).status_code == 200
        remembered = login_layer(app)._passed
        assert len(remembered) == 64
        assert list(remembered.values()) == [f'user{i}' for i in range(6, 70)]
        checked.clear()
        assert client.get('/', headers=basic('user69', 'pw-69')).status_code == 200   # remembered
        assert checked == []
        assert client.get('/', headers=basic('user0', 'pw-0')).status_code == 200     # forgotten
        assert checked == ['pw-0']
        assert len(remembered) == 64 and next(reversed(remembered.values())) == 'user0'
        assert 'user6' not in remembered.values()   # the oldest made room


def test_each_app_has_its_own_secret(dist, users):
    first, second = create_app(dist=dist, users=users), create_app(dist=dist, users=users)
    for app in (first, second):
        with TestClient(app) as client:
            client.get('/api/health')
    assert login_layer(first)._secret != login_layer(second)._secret
    assert len(login_layer(first)._secret) == 32


# ── worker threads and slots ─────────────────────────────────────────────────

def async_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver')


@contextlib.asynccontextmanager
async def serving(app):
    """A client of ``app`` between the app's start and its stop, as a server runs it (the ASGI
    lifespan, which ``httpx.ASGITransport`` alone does not send)."""
    inbox, outbox = asyncio.Queue(), asyncio.Queue()
    scope = {'type': 'lifespan', 'asgi': {'version': '3.0', 'spec_version': '2.0'}, 'state': {}}
    lifespan = asyncio.create_task(app(scope, inbox.get, outbox.put))
    await inbox.put({'type': 'lifespan.startup'})
    assert (await outbox.get())['type'] == 'lifespan.startup.complete'
    try:
        async with async_client(app) as client:
            yield client
    finally:
        await inbox.put({'type': 'lifespan.shutdown'})
        assert (await outbox.get())['type'] == 'lifespan.shutdown.complete'
        await lifespan


async def test_scrypt_never_runs_on_the_event_loop_thread(dist, users, pauses, monkeypatch):
    loop_thread = threading.get_ident()
    threads = []
    real = access.verify

    def verify(password, stored):
        threads.append(threading.get_ident())
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    async with serving(app) as client:
        assert (await client.get('/', headers=basic('kim', PASSWORD))).status_code == 200
        assert (await client.get('/', headers=basic('kim', 'wrong password!!'))).status_code == 401
        assert (await client.get('/', headers=basic('nobody', PASSWORD))).status_code == 401
    assert len(threads) == 3
    assert loop_thread not in threads


async def test_checks_run_on_the_logins_own_threads_which_stop_with_the_app(dist, users, pauses, monkeypatch):
    threads = []
    real = access.verify

    def verify(password, stored):
        threads.append(threading.current_thread())
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    async with serving(app) as client:
        assert (await client.get('/', headers=basic('kim', PASSWORD))).status_code == 200
        assert (await client.get('/', headers=basic('kim', 'wrong password!!'))).status_code == 401
    assert len(threads) == 2
    # not the event loop's default executor, shared with the features' own worker threads
    assert all(thread.name.startswith(app_module.LOGIN_THREAD_NAME) for thread in threads)
    assert not [thread for thread in threads if thread.is_alive()]   # stopped with the app


def test_the_check_threads_stop_with_the_test_client_too(login_app, monkeypatch):
    threads = []
    real = access.verify

    def verify(password, stored):
        threads.append(threading.current_thread())
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    for _ in range(2):   # a second start makes new threads
        with TestClient(login_app) as client:
            assert client.get('/', headers=basic('kim', 'wrong password!!')).status_code == 401
    assert len(threads) == 2 and threads[0] is not threads[1]
    assert not [thread for thread in threads if thread.is_alive()]


def recording_threads(monkeypatch) -> list:
    threads = []
    real = access.verify

    def verify(password, stored):
        threads.append(threading.current_thread())
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    return threads


def login_get_scope() -> dict:
    return {'type': 'http', 'method': 'GET', 'path': '/', 'raw_path': b'/', 'query_string': b'',
            'headers': [(b'host', b'testserver'),
                        (b'authorization', basic('kim', PASSWORD)['Authorization'].encode())],
            'client': ('127.0.0.1', 5), 'server': ('testserver', 80), 'scheme': 'http'}


async def answered_status(app, scope) -> int:
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    return sent[0]['status']


@pytest.mark.parametrize('ending', ['shutdown-raises', 'cancelled'])
async def test_the_check_threads_stop_however_the_lifespan_ends(users, pauses, monkeypatch, ending):
    """A lifespan that ends without ``lifespan.shutdown.complete`` or ``.failed`` — the app's
    shutdown raises before it answers, or the lifespan is cancelled (a second Ctrl+C) — still
    stops the check threads."""
    threads = recording_threads(monkeypatch)

    async def inner(scope, receive, send):
        if scope['type'] == 'lifespan':
            assert (await receive())['type'] == 'lifespan.startup'
            await send({'type': 'lifespan.startup.complete'})
            await receive()
            raise RuntimeError('the shutdown failed')
        await PlainTextResponse('ok')(scope, receive, send)

    login = BasicLogin(inner, users=users)
    inbox, outbox = asyncio.Queue(), asyncio.Queue()
    scope = {'type': 'lifespan', 'asgi': {'version': '3.0', 'spec_version': '2.0'}, 'state': {}}
    lifespan = asyncio.create_task(login(scope, inbox.get, outbox.put))
    await inbox.put({'type': 'lifespan.startup'})
    assert (await outbox.get())['type'] == 'lifespan.startup.complete'
    assert await answered_status(login, login_get_scope()) == 200
    assert len(threads) == 1 and threads[0].is_alive()
    if ending == 'cancelled':
        lifespan.cancel()
        with pytest.raises(asyncio.CancelledError):
            await lifespan
    else:
        await inbox.put({'type': 'lifespan.shutdown'})
        with pytest.raises(RuntimeError):
            await lifespan
    assert outbox.empty()
    assert not threads[0].is_alive()


async def test_a_login_dropped_without_a_stop_lets_its_threads_go(users, pauses, monkeypatch):
    """The fallback: a BasicLogin that is never stopped (no lifespan, no ``close()``) and is let go
    tells its threads to stop; nothing it made keeps it alive."""
    threads = recording_threads(monkeypatch)

    async def inner(scope, receive, send):
        await PlainTextResponse('ok')(scope, receive, send)

    login = BasicLogin(inner, users=users)
    assert await answered_status(login, login_get_scope()) == 200
    assert threads[0].is_alive()
    gone = weakref.ref(login)
    del login
    gc.collect()
    assert gone() is None
    threads[0].join(timeout=10)
    assert not threads[0].is_alive()


NEVER_STOPPED = """
import asyncio, sys, threading
from research_desk.core import settings
settings.ENV_FILE_ENABLED = False   # never this PC's real .env
from starlette.responses import PlainTextResponse
from research_desk.web import access
from research_desk.web.app import BasicLogin, LOGIN_THREAD_NAME

async def inner(scope, receive, send):
    await PlainTextResponse('ok')(scope, receive, send)

login = BasicLogin(inner, users={'kim': access.parse_hash(access.hash_password(sys.argv[1]))})
scope = {'type': 'http', 'method': 'GET', 'path': '/', 'raw_path': b'/', 'query_string': b'',
         'headers': [(b'host', b'testserver'), (b'authorization', sys.argv[2].encode())],
         'client': ('127.0.0.1', 5), 'server': ('testserver', 80), 'scheme': 'http'}

async def receive():
    return {'type': 'http.request', 'body': b'', 'more_body': False}

sent = []

async def send(message):
    sent.append(message)

asyncio.run(login(scope, receive, send))
alive = [t for t in threading.enumerate() if t.name.startswith(LOGIN_THREAD_NAME)]
print(sent[0]['status'], len(alive), flush=True)
"""


def test_a_process_with_check_threads_that_were_never_stopped_still_ends(tmp_path):
    """No lifespan, no ``close()``, the BasicLogin still held at the end: the process ends at once.
    The process reads no .env (switched off first), gets a hand-built environment, serves nothing
    and runs in an empty folder; on a hang the timeout kills it."""
    environment = {name: os.environ[name] for name in ('SYSTEMROOT', 'PATH', 'TEMP', 'TMP') if name in os.environ}
    environment.update(PYTHONIOENCODING='utf-8', PYTHONPATH=str(REPOSITORY))
    started = time.monotonic()
    result = subprocess.run([sys.executable, '-c', NEVER_STOPPED, PASSWORD, basic('kim', PASSWORD)['Authorization']],
                            cwd=tmp_path, env=environment, capture_output=True, text=True, encoding='utf-8',
                            timeout=60)
    assert (result.returncode, result.stdout) == (0, '200 1\n'), result.stderr
    assert time.monotonic() - started < 30


async def test_a_cancelled_request_does_not_let_a_fifth_check_start(dist, users, pauses, monkeypatch):
    """A browser that gives up on a request cannot stop its scrypt (a thread cannot be cancelled):
    the check keeps its thread until it ends, so waves of abandoned requests never run more than
    ``LOGIN_SLOTS`` checks at once; a check still waiting for a thread is dropped."""
    lock = threading.Lock()
    running, most, started = [0], [0], [0]

    def verify(password, stored):
        with lock:
            running[0] += 1
            started[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.35)
        with lock:
            running[0] -= 1
        return False

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    async with serving(app) as client:
        for wave in range(3):
            requests = [asyncio.create_task(client.get('/', headers=basic('kim', f'wrong password {wave}{i}')))
                        for i in range(4)]
            await asyncio.sleep(0.05)   # the four checks are running
            for request in requests:
                request.cancel()
            await asyncio.gather(*requests, return_exceptions=True)
    # the stop waited for the checks still running
    assert running[0] == 0
    assert app_module.LOGIN_SLOTS == 4
    assert 1 <= most[0] <= app_module.LOGIN_SLOTS
    assert started[0] <= app_module.LOGIN_SLOTS   # the later waves waited for a thread and were dropped


async def test_over_the_waiting_bound_a_login_is_503_at_once(dist, users, pauses, monkeypatch):
    release = threading.Event()
    checked = []

    def verify(password, stored):
        checked.append(password)
        release.wait(10)
        return False

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    admitted = app_module.LOGIN_SLOTS + app_module.LOGIN_WAITING
    assert (app_module.LOGIN_SLOTS, app_module.LOGIN_WAITING) == (4, 16)
    try:
        async with serving(app) as client:
            requests = [asyncio.create_task(client.get('/', headers=basic('kim', f'wrong password {i:02}')))
                        for i in range(admitted + 5)]
            deadline = time.monotonic() + 5
            while sum(request.done() for request in requests) < 5 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            answered = [request.result() for request in requests if request.done()]
            # the five over the bound are answered while every admitted check still waits
            assert [answer.status_code for answer in answered] == [503] * 5
            assert not release.is_set()
            release.set()
            answers = await asyncio.gather(*requests)
    finally:
        release.set()
    busy = [answer for answer in answers if answer.status_code == 503]
    assert len(busy) == 5
    assert [answer.status_code for answer in answers].count(401) == admitted
    for answer in busy:
        assert answer.json() == {'detail': '로그인 확인이 밀려 있습니다. 잠시 뒤 다시 시도해 주세요.'}
        assert answer.headers['retry-after'] == '1'
        assert 'www-authenticate' not in answer.headers
    assert len(checked) == admitted   # no check for the busy answers
    assert pauses.count(app_module.FAILED_LOGIN_DELAY_S) == admitted   # no wait before a busy answer


async def test_a_remembered_login_passes_while_checks_are_busy(dist, users, pauses, monkeypatch):
    release = threading.Event()
    real = access.verify

    def verify(password, stored):
        if password != PASSWORD:
            release.wait(10)
        return real(password, stored)

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    admitted = app_module.LOGIN_SLOTS + app_module.LOGIN_WAITING
    try:
        async with serving(app) as client:
            assert (await client.get('/', headers=basic('kim', PASSWORD))).status_code == 200
            flood = [asyncio.create_task(client.get('/', headers=basic('kim', f'wrong password {i:02}')))
                     for i in range(admitted + 3)]
            await asyncio.sleep(0.1)
            remembered = await client.get('/', headers=basic('kim', PASSWORD))
            assert remembered.status_code == 200   # no check: the memory answers
            release.set()
            await asyncio.gather(*flood)
    finally:
        release.set()


async def test_at_most_4_checks_run_at_once(dist, users, pauses, monkeypatch):
    lock = threading.Lock()
    running, most, done = [0], [0], []

    def verify(password, stored):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.1)
        with lock:
            running[0] -= 1
            done.append(password)
        return False

    monkeypatch.setattr(access, 'verify', verify)
    app = create_app(dist=dist, users=users)
    async with serving(app) as client:
        answers = await asyncio.gather(*[client.get('/', headers=basic('kim', f'wrong password {i:02}'))
                                         for i in range(10)])
    assert [answer.status_code for answer in answers] == [401] * 10
    assert len(done) == 10
    assert app_module.LOGIN_SLOTS == 4
    assert most[0] == 4


# ── its place among the common devices ───────────────────────────────────────

def test_the_login_runs_before_the_origin_and_host_checks(login_app):
    credentials = basic('kim', PASSWORD)
    other_host = {'host': 'example.com'}
    other_origin = {'origin': 'https://example.com'}
    with TestClient(login_app) as client:
        assert client.get('/', headers=other_host).status_code == 401
        assert client.post(UNDO, headers=other_origin).status_code == 401
        host = client.get('/', headers=other_host | credentials)
        origin = client.post(UNDO, headers=other_origin | credentials)
        own = client.post(UNDO, headers={'origin': 'http://127.0.0.1:8520'} | credentials)
    assert (host.status_code, host.text) == (400, 'Invalid host header')
    assert (origin.status_code, origin.json()) == (403, FORBIDDEN)
    assert (own.status_code, own.json()) == (409, UNDO_UNKNOWN)
    classes = [middleware.cls for middleware in login_app.user_middleware]
    assert classes[0] is BasicLogin and classes.count(BasicLogin) == 1   # the outermost


# ── requests another site's page sends ───────────────────────────────────────

IMAGE = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Dest': 'image'}
NAVIGATE = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}


@pytest.mark.parametrize('method,address,headers', [
    ('GET', '/api/review/1/pages/1', IMAGE),
    ('GET', '/api/reports/1/pdf', IMAGE | {'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Mode': 'navigate'}),
    ('GET', '/api/workspace', {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'cors'}),
    ('GET', '/assets/app.js', {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors'}),
    ('GET', '/', {'Sec-Fetch-Site': 'Cross-Site'}),
    ('POST', UNDO, NAVIGATE),                                      # a form of another site
    ('POST', UNDO, {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'cors'}),
    ('HEAD', '/', NAVIGATE),
])
def test_a_cross_site_request_is_403_before_the_login_even_with_it(login_app, checks, method, address,
                                                                  headers):
    with TestClient(login_app) as client:
        response = client.request(method, address, headers=headers | basic('kim', PASSWORD))
    assert response.status_code == 403
    if method != 'HEAD':
        assert response.json() == FORBIDDEN
    assert checks == []   # refused before any check


def test_a_cross_site_move_to_a_page_still_logs_in(login_app):
    without_dest = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate'}
    with TestClient(login_app) as client:
        asked = client.get('/', headers=NAVIGATE)
        opened = client.get('/', headers=NAVIGATE | basic('kim', PASSWORD))
        pdf_link = client.get('/api/reports/1/pdf', headers=NAVIGATE)
        older_browser = client.get('/', headers=without_dest | basic('kim', PASSWORD))
    assert (asked.status_code, asked.headers['www-authenticate']) == (401, CHALLENGE)
    assert (opened.status_code, opened.content) == (200, INDEX_HTML)
    assert pdf_link.status_code == 401   # opened from a link: the login decides
    assert older_browser.status_code == 200


@pytest.mark.parametrize('site', ['same-origin', 'none', None])   # same-site taken out on purpose
def test_other_requests_are_left_to_the_login(login_app, site):
    headers = {'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Dest': 'image'}
    if site:
        headers['Sec-Fetch-Site'] = site
    with TestClient(login_app) as client:
        assert client.get('/assets/app.js', headers=headers).status_code == 401
        assert client.get('/assets/app.js', headers=headers | basic('kim', PASSWORD)).content == APP_JS
        assert client.post(UNDO, headers=headers | basic('kim', PASSWORD)).json() == UNDO_UNKNOWN


SAME_SITE_REQUESTS = [
    ('GET', '/api/review/1/pages/1', {'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Dest': 'image'}),
    ('GET', '/api/reports/1/pdf', {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'iframe'}),
    ('GET', '/api/workspace', {'Sec-Fetch-Mode': 'cors'}),
    ('GET', '/assets/app.js', {'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Dest': 'script'}),
    ('GET', '/', {}),
    ('POST', UNDO, {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}),   # a form
    ('PUT', '/api/favorites/016360', {'Sec-Fetch-Mode': 'cors'}),
    ('HEAD', '/', {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}),
]


@pytest.mark.parametrize('method,address,headers', SAME_SITE_REQUESTS,
                         ids=['image', 'frame', 'fetch', 'script', 'no mode', 'form', 'put', 'head'])
def test_a_same_site_request_that_is_not_a_move_to_a_page_is_403_too(login_app, checks, method, address,
                                                                    headers):
    """A sibling subdomain or another port of the same host is ``same-site``, not ``same-origin``:
    its page may not use the saved login either."""
    with TestClient(login_app) as client:
        response = client.request(method, address,
                                  headers=headers | {'Sec-Fetch-Site': 'Same-Site'} | basic('kim', PASSWORD))
    assert response.status_code == 403
    if method != 'HEAD':
        assert response.json() == FORBIDDEN
    assert checks == []


def test_a_same_site_move_to_a_page_still_logs_in(login_app):
    move = {'Sec-Fetch-Site': 'same-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
    with TestClient(login_app) as client:
        assert client.get('/', headers=move).status_code == 401
        assert client.get('/', headers=move | basic('kim', PASSWORD)).content == INDEX_HTML


def test_health_is_open_to_another_site_too(login_app):
    with TestClient(login_app) as client:
        assert client.get('/api/health', headers=IMAGE).json() == {'status': 'ok'}


def test_without_login_another_sites_reads_are_not_refused(app):
    with TestClient(app) as client:
        assert client.get('/assets/app.js', headers=IMAGE).content == APP_JS
        assert client.get('/api/health', headers=IMAGE).status_code == 200


# ── the audit lines ──────────────────────────────────────────────────────────

def test_a_logged_in_write_leaves_one_line_with_the_name_method_path_and_status(login_app, caplog):
    """Changed on purpose: the line ends with the answer's status (it is written after it)."""
    credentials = basic('kim', PASSWORD)
    with caplog.at_level(logging.INFO, logger=AUDIT), TestClient(login_app) as client:
        client.get('/', headers=credentials)
        client.get('/api/review', headers=credentials, params={'skipped': 1})
        client.post(UNDO, headers=credentials)
        client.delete('/api/reports/7/analysis', headers=credentials)
        client.post('/api/review/undo/a%0Ab', headers=credentials)
    lines = audit_lines(caplog)
    assert lines == ['웹 쓰기 요청: kim POST /api/review/undo/unknown 409',
                     '웹 쓰기 요청: kim DELETE /api/reports/7/analysis 503',
                     '웹 쓰기 요청: kim POST /api/review/undo/a?b 409']   # one line, even with %0A
    token = credentials['Authorization'].split()[1]
    for record in caplog.records:
        assert PASSWORD not in record.getMessage() and token not in record.getMessage()


async def test_the_client_address_in_a_failed_login_line_is_printable(login_app, caplog):
    """The address comes from the server (``proxy_headers=False``: never X-Forwarded-For), yet the
    line puts it through the same filter as a path: one line whatever it holds."""
    transport = httpx.ASGITransport(app=login_app, client=('10.0.0.9\n웹 로그인 실패: kim (1.2.3.4)\t', 5))
    with caplog.at_level(logging.INFO, logger=AUDIT):
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
            assert (await client.get('/', headers=basic('kim', 'wrong password!!'))).status_code == 401
    assert audit_lines(caplog) == ['웹 로그인 실패: kim (10.0.0.9?웹 로그인 실패: kim (1.2.3.4)?)']


def test_the_write_line_is_written_after_the_answer_with_its_status(login_app, caplog):
    """A write the origin or host check refuses, or that no address takes, is told from one that
    ran: the line comes after the answer and carries its status."""
    seen_while_running = []

    async def probe():
        seen_while_running.append(list(audit_lines(caplog)))
        return {'ok': True}

    async def broken():
        raise RuntimeError('boom')

    login_app.post('/api/probe')(probe)
    login_app.post('/api/broken')(broken)
    login = basic('kim', PASSWORD)
    with caplog.at_level(logging.INFO, logger=AUDIT), TestClient(login_app, raise_server_exceptions=False) as client:
        assert client.post('/api/probe', headers=login).json() == {'ok': True}
        assert client.post(UNDO, headers=login | {'Origin': 'https://evil.com'}).status_code == 403
        assert client.post(UNDO, headers=login | {'host': 'evil.com'}).status_code == 400
        assert client.post('/api/nowhere', headers=login).status_code == 404
        assert client.post('/api/health', headers=login).status_code == 405
        assert client.post('/api/broken', headers=login).status_code == 503
    assert seen_while_running == [[]]   # nothing written before the answer
    assert audit_lines(caplog) == ['웹 쓰기 요청: kim POST /api/probe 200',
                                   f'웹 쓰기 요청: kim POST {UNDO} 403',
                                   f'웹 쓰기 요청: kim POST {UNDO} 400',
                                   '웹 쓰기 요청: kim POST /api/nowhere 404',
                                   '웹 쓰기 요청: kim POST /api/health 405',
                                   '웹 쓰기 요청: kim POST /api/broken 503']


async def test_a_write_cut_off_before_any_answer_is_logged_with_a_dash(users, caplog):
    async def cut_off(scope, receive, send):
        raise asyncio.CancelledError()   # the client went away while the write ran

    login = BasicLogin(cut_off, users=users)
    scope = {'type': 'http', 'method': 'POST', 'path': UNDO, 'raw_path': UNDO.encode(), 'query_string': b'',
             'headers': [(b'host', b'testserver'),
                         (b'authorization', basic('kim', PASSWORD)['Authorization'].encode())],
             'client': ('127.0.0.1', 5), 'server': ('testserver', 80), 'scheme': 'http'}

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        raise AssertionError('nothing is answered')

    try:
        with caplog.at_level(logging.INFO, logger=AUDIT), pytest.raises(asyncio.CancelledError):
            await login(scope, receive, send)
    finally:
        login.close()
    assert audit_lines(caplog) == [f'웹 쓰기 요청: kim POST {UNDO} -']


def test_a_name_cannot_borrow_a_remembered_login_across_the_separator(dist, pauses, checks):
    """The memory's key is an HMAC of the name, its length and the password: ``kim\0part1`` with
    ``part2…`` is not ``kim`` with ``part1\0part2…``, even when that is kim's password."""
    password = 'part1\0part2 long enough'
    app = create_app(dist=dist, users={'kim': access.parse_hash(access.hash_password(password))})
    with TestClient(app) as client:
        assert client.get('/', headers=basic('kim', password)).status_code == 200
        borrowed = client.get('/', headers=basic('kim\0part1', 'part2 long enough'))
    assert borrowed.status_code == 401


def test_a_wrong_password_leaves_one_line_without_the_password(login_app, caplog):
    with caplog.at_level(logging.INFO, logger=AUDIT), TestClient(login_app) as client:
        client.post(UNDO, headers=basic('kim', 'wrong password!!'))
        client.get('/', headers=basic('bad name\nforged', 'wrong password!!'))
        client.get('/')   # nothing sent: no line
    lines = audit_lines(caplog)
    assert lines == ['웹 로그인 실패: kim (testclient)', '웹 로그인 실패: ? (testclient)']
    assert all('wrong password' not in line for line in lines)
    assert not [line for line in lines if line.startswith('웹 쓰기 요청')]   # refused: not a write


# ── no other site's frame ────────────────────────────────────────────────────

FRAME_HEADERS = {'x-frame-options': 'SAMEORIGIN', 'content-security-policy': "frame-ancestors 'self'"}


def frame_headers(response) -> dict:
    return {name: response.headers.get_list(name) for name in FRAME_HEADERS}


def test_under_login_every_answer_forbids_another_sites_frame(login_app, checks):
    async def broken():
        raise RuntimeError('boom')

    login_app.get('/api/broken')(broken)
    login = basic('kim', PASSWORD)
    with TestClient(login_app, raise_server_exceptions=False) as client:
        answers = {
            'health': client.get('/api/health'),
            'no login': client.get('/'),
            'wrong password': client.get('/', headers=basic('kim', 'wrong password!!')),
            'page': client.get('/', headers=login),
            'head': client.head('/', headers=login),
            'asset': client.get('/assets/app.js', headers=login),
            'redirect': client.get('/assets', headers=login, follow_redirects=False),
            'not found': client.get('/api/nothing', headers=login),
            'pdf not ready': client.get('/api/reports/1/pdf', headers=login),
            'write': client.post(UNDO, headers=login),
            'other origin': client.post(UNDO, headers=login | {'Origin': 'https://evil.com'}),
            'other site': client.get('/', headers=login | IMAGE),
            'bad host': client.get('/', headers=login | {'host': 'evil.com'}),
            'error': client.get('/api/broken', headers=login),
        }
    statuses = {name: response.status_code for name, response in answers.items()}
    assert statuses == {'health': 200, 'no login': 401, 'wrong password': 401, 'page': 200, 'head': 405,
                        'asset': 200, 'redirect': 307, 'not found': 404, 'pdf not ready': 503, 'write': 409,
                        'other origin': 403, 'other site': 403, 'bad host': 400, 'error': 503}
    assert answers['error'].json() == {'detail': app_module.UNEXPECTED}
    for name, response in answers.items():
        assert frame_headers(response) == {key: [value] for key, value in FRAME_HEADERS.items()}, name


async def test_the_busy_answer_forbids_another_sites_frame_too(login_app, monkeypatch):
    async def busy(self, password, stored):
        raise app_module._Busy()

    monkeypatch.setattr(BasicLogin, '_verify', busy)
    async with serving(login_app) as client:
        response = await client.get('/', headers=basic('kim', PASSWORD))
    assert (response.status_code, response.json()) == (503, {'detail': app_module.BUSY})
    assert frame_headers(response) == {key: [value] for key, value in FRAME_HEADERS.items()}


def test_the_screens_own_pdf_frame_is_same_origin(login_app):
    """The compare view puts ``/api/reports/<id>/pdf`` in an ``<iframe>`` of the same page: the
    browser marks it ``same-origin``, and ``SAMEORIGIN`` / ``'self'`` let it show."""
    frame = {'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'iframe'}
    with TestClient(login_app) as client:
        response = client.get('/assets/app.js', headers=frame | basic('kim', PASSWORD))
    assert response.content == APP_JS


def test_without_login_no_answer_carries_the_frame_headers(app):
    with TestClient(app) as client:
        for response in (client.get('/api/health'), client.get('/'), client.get('/assets/app.js'),
                         client.post(UNDO), client.get('/', headers={'host': 'evil.com'})):
            assert frame_headers(response) == {name: [] for name in FRAME_HEADERS}
