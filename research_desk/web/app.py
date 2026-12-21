"""The web app: common devices, error answers, screen files and the feature list (spec §6, §9.9).

``create_app(dist=None)`` builds the app the ``web`` command serves. It only registers; the work
happens in the features. The common devices are the old app's (langgraph_tagger/workspace/api.py):

- ``FastAPI(title='Research Desk', docs_url=None, redoc_url=None)``: ``/openapi.json`` stays on,
  the docs pages are off.
- Hosts: only ``127.0.0.1``, ``localhost`` and ``testserver`` (anything else: 400 ``Invalid host
  header``). ``HostCheck`` answers as Starlette's ``TrustedHostMiddleware`` did, and also reads an
  IPv6 host in brackets (``[::1]:8520``), which the ``web`` command adds. Unlike it, two ``Host``
  headers or a port that is not 1 to 65535 in digits is 400 too (no browser sends either).
- Origins: a request other than GET / HEAD / OPTIONS whose ``Origin`` is not ``127.0.0.1:8520``,
  ``localhost:8520``, ``127.0.0.1:5173`` or ``localhost:5173`` → 403 ``허용되지 않은 요청입니다.``.
  These own pages may write over ``http`` or ``https`` (as the old ``host:port`` comparison let
  them); like an origin added with ``added_origins`` (``WEB_ALLOWED_ORIGINS``), they are compared
  scheme, host and port (``access.origin_key``): a default port is the same written or not
  (``http://localhost`` is the own page on port 80), and ``ftp://``, ``javascript://`` or a path
  match nothing. An empty ``Origin`` or one that cannot be read as an origin
  (``http://[``) is 403 too, never an error; only a write without the header goes through. The
  host check is added first and the origin check second, as before, so the origin check still
  runs first.
- A feature that cannot prepare raises ``core.settings.NotReady`` → 503 ``{"detail": "<기능 이름>
  기능을 지금 쓸 수 없습니다: <이유>"}`` and one warning line in the local log (the reason holds
  no path, key or traceback), so only that feature's addresses stop.
- Any other unexpected error → logged with its traceback, 503 with a fixed sentence.

Login (``users``, the parsed ``WEB_AUTH_USERS``; none by default): ``BasicLogin``, HTTP Basic over
every request but ``GET /api/health`` (the screen files too, and any other method on
``/api/health``), added last so it runs first. It is the one door: only the lifespan and ``GET
/api/health`` pass it untouched, and a websocket is closed with 1008 before it is accepted (there
is no websocket address, and none may open without the login). Every answer under the login —
the open health check's, the login's own 401 / 403 / 503 and an unexpected error's 503 too —
carries ``X-Frame-Options: SAMEORIGIN`` and ``Content-Security-Policy: frame-ancestors 'self'``
(``FRAME_HEADERS``): no other site may show a page of the app in a frame; the screen's own PDF
frame is the same origin. First, a request the browser marks ``Sec-Fetch-Site: cross-site`` or
``same-site`` (a sibling subdomain, another port of the same host) is 403 ``허용되지 않은
요청입니다.`` unless it is a top-level move to a page (GET with ``Sec-Fetch-Mode: navigate`` and
``Sec-Fetch-Dest: document`` or none): another page's image tag, frame or script would otherwise
ride on the saved login (to pull PDFs one by one, say). Without a
known name and its password: 401 ``{"detail": "인증이 필요합니다."}`` with ``WWW-Authenticate:
Basic realm="Research Desk", charset="UTF-8"``. A password is checked with scrypt
(``access.verify``) on the login's own ``LOGIN_SLOTS`` (4) threads, so at most 4 at once even when
browsers give up on their requests; at most ``LOGIN_WAITING`` (16) more checks wait for a thread,
and a request beyond that is 503 ``{"detail": "로그인 확인이 밀려 있습니다. 잠시 뒤 다시 시도해
주세요."}`` (``Retry-After: 1``) at once, without a check. The threads stop when the app stops,
however its lifespan ends, or when the login is let go unstopped; they never keep the process
from ending. An
unknown name is checked against a random hash, so it costs the same; a wrong one waits
``FAILED_LOGIN_DELAY_S`` before its 401. A header that is not Basic credentials (another scheme,
bad base64, no colon, over 4096 bytes, a password over 1024 bytes — ``access.basic_credentials``)
is a 401 at once, without any check or wait: it guesses no password. A name and password that passed are remembered (at most ``LOGIN_CACHE_SIZE``, 64,
the oldest forgotten first) under an HMAC of ``<이름 길이>:<이름>\\0<비밀번호>`` with a secret made for this process,
never under the header itself. Each request other than GET / HEAD / OPTIONS of a logged-in user
leaves one line ``웹 쓰기 요청: <이름> <메서드> <경로> <상태>`` on the ``research_desk.web.audit`` logger,
written after the answer with its status (503 when an exception came before any answer, ``-`` when
the request was cut off before one); a
wrong password leaves ``웹 로그인 실패: <이름> (<접속 주소>)`` there (the name only when it has the
name shape; the address — the real peer, as ``serve()`` runs uvicorn with ``proxy_headers=False``
— with control characters as ``?``). Neither line holds a password or a header.

``GET /api/health`` → ``{"status": "ok"}``, whatever feature is broken. ``FEATURES`` is the one
place features are wired, in this order, each by ``feature_router(feature)`` (spec §13): the
window's ``web_router()`` when it has one, else its ``router``. A window that also binds a command
(``register_jobs``, imported by ``cli.py`` for every command) cannot bind its router, since that
loads FastAPI; it has ``web_router()``, which imports its router when called — so FastAPI and that
feature's web side load when the app is made, never when the window is imported. (Once called,
such a package also has an attribute ``router``: its router submodule, not a router. That is why
``web_router`` is looked at first.)

Screen files come from ``dist`` (default ``DEFAULT_DIST`` = ``<repository>/frontend/dist``). When
that folder exists as the app is made, ``/assets`` serves ``dist/assets``. ``GET /`` serves
``dist/index.html`` with ``Cache-Control: no-cache``, looked up on each request; without it, 503
``프론트엔드를 먼저 빌드해 주세요: cd frontend && npm run build``.

The ``web`` command passes its settings in (``web.settings``): the host list with ``[::1]`` and
``WEB_ALLOWED_HOSTS``, the own pages on the real port with ``[::1]``, ``WEB_ALLOWED_ORIGINS`` and
``WEB_AUTH_USERS``. ``create_app()`` without them is the app described above.

Making the app reads no setting and touches no DB or AI (each feature prepares on first use), and
importing this module makes no app.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import weakref
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Collection, Mapping, Optional, Union

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from research_desk.core.settings import NotReady
from research_desk.features import companies, compare, coverage, flows, freshness, peers, reports, review

from . import access

logger = logging.getLogger(__name__)
AUDIT_LOGGER = 'research_desk.web.audit'
audit = logging.getLogger(AUDIT_LOGGER)

# The feature registration list (spec §2, §13): a feature with web addresses is one more name here.
FEATURES = [companies, reports, compare, coverage, review, peers, freshness, flows]

TITLE = 'Research Desk'
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
# This server's own pages and the frontend dev server's.
ALLOWED_ORIGINS = ('127.0.0.1:8520', 'localhost:8520', '127.0.0.1:5173', 'localhost:5173')
SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')

FORBIDDEN = '허용되지 않은 요청입니다.'
UNEXPECTED = '데이터를 불러오거나 분석하지 못했습니다. 연결 상태를 확인하고 다시 시도해 주세요.'
BUILD_FIRST = '프론트엔드를 먼저 빌드해 주세요: cd frontend && npm run build'

# Login (only when users are given)
UNAUTHORIZED = '인증이 필요합니다.'
CHALLENGE = 'Basic realm="Research Desk", charset="UTF-8"'
BUSY = '로그인 확인이 밀려 있습니다. 잠시 뒤 다시 시도해 주세요.'
OPEN_PATH = '/api/health'
LOGIN_SLOTS = 4          # scrypt checks running at once: the login's own threads
LOGIN_WAITING = 16       # checks that may wait for one of them; any more: 503 BUSY at once
LOGIN_THREAD_NAME = 'research-desk-login'
LOGIN_CACHE_SIZE = 64
FAILED_LOGIN_DELAY_S = 1.0
# Under the login no other site may show a page of this app in a frame (a click-through over a
# write button); the screen's own PDF frame is the same origin, which both allow.
FRAME_HEADERS = ((b'x-frame-options', b'SAMEORIGIN'), (b'content-security-policy', b"frame-ancestors 'self'"))

# web -> research_desk -> repository
DEFAULT_DIST = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'

PathLike = Union[str, os.PathLike]


PORT_DIGITS = re.compile(r'[0-9]{1,5}')


def _is_port(text: str) -> bool:
    """A port as a ``Host`` header carries it: 1 to 65535 in ASCII digits."""
    return PORT_DIGITS.fullmatch(text) is not None and 1 <= int(text) <= 65535


def host_name(header: str) -> str:
    """The host of a ``Host`` header without its port: ``127.0.0.1:8520`` → ``127.0.0.1``,
    ``[::1]:8520`` → ``[::1]`` (an IPv6 host keeps its brackets). A port must be 1 to 65535 in
    digits; anything else after the host (``:abc``, ``:@evil.com``, an empty port, a second
    colon, text after the closing bracket) leaves the header whole, so it matches no host."""
    if header.startswith('['):
        end = header.find(']')
        if end == -1:
            return header
        host, rest = header[:end + 1], header[end + 1:]
    else:
        host, colon, port = header.partition(':')
        rest = colon + port
    if rest and not (rest.startswith(':') and _is_port(rest[1:])):
        return header
    return host


class HostCheck:
    """The host check: Starlette's ``TrustedHostMiddleware`` with exact names only (no ``*``, no
    ``www.`` redirect), which also reads an IPv6 host in brackets — ``TrustedHostMiddleware`` cuts
    ``[::1]:8520`` at the first colon, so ``[::1]`` could never be let in. A request needs exactly
    one ``Host`` header whose port, if it has one, is 1 to 65535 in digits; for such a header it
    answers as ``TrustedHostMiddleware`` did: a host not in the list, compared exactly, port
    ignored, is 400 ``Invalid host header`` (plain text). Two ``Host`` headers or a port that is
    not one (``127.0.0.1:@evil.com``) is the same 400 — where ``TrustedHostMiddleware`` read the
    first header up to the first colon and let it in, and ``GET /assets`` then redirected to the
    host the header named. No browser sends either, so a browser's request gets the old answer."""

    def __init__(self, app: ASGIApp, allowed_hosts: Collection[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] not in ('http', 'websocket'):
            await self.app(scope, receive, send)
            return
        hosts = Headers(scope=scope).getlist('host')
        if len(hosts) == 1 and host_name(hosts[0]) in self.allowed_hosts:
            await self.app(scope, receive, send)
            return
        await PlainTextResponse('Invalid host header', status_code=400)(scope, receive, send)


def own_origin_keys(own_origins: Collection[str]) -> frozenset:
    """The ``access.origin_key`` keys of the own pages ``host:port`` (``127.0.0.1:8520``,
    ``[::1]:8520``): each as ``http`` and as ``https``, as the old ``host:port`` comparison let
    both write. ValueError for an item that is not ``host:port``."""
    keys = set()
    for item in own_origins:
        for scheme in ('http', 'https'):
            key = access.origin_key(f'{scheme}://{item}')
            if key is None or ':' not in item.rpartition(']')[2]:
                raise ValueError(f'an own origin must be host:port, got {item!r}')
            keys.add(key)
    return frozenset(keys)


def origin_check(own_origins: Collection[str], added_origins: Collection[access.Origin]):
    """The origin check: refuse a write (403) whose ``Origin`` is neither one of ``own_origins``
    (``host:port`` — the loopback pages — over ``http`` or ``https``) nor one of
    ``added_origins``. Both are compared as ``access.origin_key`` keys: scheme, host and port, a
    default port (http 80, https 443) the same whether written or not — so ``http://localhost``
    is the own page on port 80, and ``ftp://``, ``javascript://`` or a path match nothing."""
    allowed_keys = own_origin_keys(own_origins) | frozenset(added_origins)

    def allowed(origin: str) -> bool:
        """Whether ``origin`` may write; never raises (``origin_key`` reads ``http://[`` as None)."""
        return access.origin_key(origin) in allowed_keys

    async def local_writes(request: Request, call_next):
        """Refuse a write from a page of another origin (403). An ``Origin`` header that names no
        origin (empty, malformed) is another origin too; only a write without the header (a
        script on this PC) is let through."""
        if request.method not in SAFE_METHODS:
            origin = request.headers.get('origin')
            if origin is not None and not allowed(origin):
                return JSONResponse({'detail': FORBIDDEN}, status_code=403)
        return await call_next(request)

    return local_writes


def _printable(text: str) -> str:
    """``text`` for one log line: control characters (a decoded ``%0A`` in a path) become ``?``."""
    return ''.join(char if char.isprintable() else '?' for char in text)


def _from_another_page(method: str, headers: Headers) -> bool:
    """A request the browser marks as sent by a page of another origin (``Sec-Fetch-Site:
    cross-site``, or ``same-site`` — a sibling subdomain, another port of the same host) that is
    not a top-level move to a page (a GET with ``Sec-Fetch-Mode: navigate`` whose
    ``Sec-Fetch-Dest`` is ``document`` or absent): an image, a script, a fetch, a frame or a form
    of that page, which the browser would send with the saved login."""
    def value(name: str) -> str:
        return headers.get(name, '').strip().lower()

    if value('sec-fetch-site') not in ('cross-site', 'same-site'):
        return False
    top_level = method == 'GET' and value('sec-fetch-mode') == 'navigate' \
        and value('sec-fetch-dest') in ('document', '')
    return not top_level


def _framed(send: Send) -> Send:
    """``send`` that puts ``FRAME_HEADERS`` on the answer (once: any the app set are replaced)."""
    names = {name for name, _ in FRAME_HEADERS}

    async def framed_send(message) -> None:
        if message['type'] == 'http.response.start':
            kept = [(name, value) for name, value in message.get('headers', []) if name.lower() not in names]
            message = {**message, 'headers': kept + list(FRAME_HEADERS)}
        await send(message)

    return framed_send


async def _pause_after_failure(seconds: float) -> None:
    """The wait before a wrong login's 401 (a slower guess); off the worker threads."""
    if seconds > 0:
        await asyncio.sleep(seconds)


class _Busy(Exception):
    """Too many checks are running or waiting already: the request gets 503 ``BUSY`` at once."""


def _let_the_threads_go(box: list) -> None:
    """The fallback of a ``BasicLogin`` that was never stopped and is let go (or the process
    ends): its check threads are told to stop, a check still waiting is dropped. No wait — it may
    run on any thread, one of those included."""
    threads, box[0] = box[0], None
    if threads is not None:
        threads.shutdown(wait=False, cancel_futures=True)


class BasicLogin:
    """HTTP Basic login over the whole app but ``GET OPEN_PATH`` (see the module text).

    Pure ASGI, so a PDF streams through it untouched. ``users``: name → ``access.PasswordHash``.
    The passed-login memory lives on the event loop thread; ``access.verify`` runs on the login's
    own ``LOGIN_SLOTS`` threads (``_check_threads``), never on the event loop's default executor
    that the features' own worker threads use. A check is counted from the moment it is handed
    to those threads until its thread is done with it — not until its request ends: a browser
    that gives up on a request cannot stop a scrypt that has started, so a cancelled request
    keeps its thread busy and cannot make room for a fifth one (a check still waiting for a
    thread is dropped). At most ``LOGIN_SLOTS + LOGIN_WAITING`` checks are counted at once; a
    request that would be one more is answered 503 ``BUSY`` without a check or a wait. The
    threads stop when the app stops (the lifespan's shutdown), whenever the lifespan call ends
    otherwise (its shutdown raised, it was cancelled), on ``close()``, and — the fallback — when
    the BasicLogin is let go without any of those. An idle thread never keeps the process from
    ending (Python wakes the pool's threads when it exits); a running check ends in tens of
    milliseconds."""

    def __init__(self, app: ASGIApp, users: Mapping[str, access.PasswordHash]) -> None:
        self.app = app
        self.users = dict(users)
        self.failure_delay = FAILED_LOGIN_DELAY_S
        self._secret = secrets.token_bytes(32)
        self._unknown = access.dummy_hash()
        self._passed: OrderedDict[bytes, str] = OrderedDict()
        # the check threads, in a box the fallback holds (it must not hold self)
        self._threads: list[Optional[ThreadPoolExecutor]] = [None]
        weakref.finalize(self, _let_the_threads_go, self._threads)
        self._counted = 0                     # checks handed to the threads, not yet done
        self._counted_lock = threading.Lock()   # the threads' done callbacks count down

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'lifespan':
            try:
                await self.app(scope, receive, self._stopping_with_the_app(send))
            finally:
                self.close()   # however the lifespan ended: shut down, failed, raised, cancelled
            return
        if scope['type'] != 'http':
            # No feature has a websocket address, and none may ever open one without the login:
            # closed before it is accepted (the server answers the handshake 403).
            if scope['type'] == 'websocket':
                await WebSocketClose(code=1008)(scope, receive, send)
            return
        send = _framed(send)   # every answer under the login, the open health check's too
        if scope['method'] == 'GET' and scope['path'] == OPEN_PATH:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if _from_another_page(scope['method'], headers):
            await JSONResponse({'detail': FORBIDDEN}, status_code=403)(scope, receive, send)
            return
        try:
            name = await self._login(headers.get('authorization'), scope)
        except _Busy:
            response = JSONResponse({'detail': BUSY}, status_code=503, headers={'Retry-After': '1'})
            await response(scope, receive, send)
            return
        if name is None:
            response = JSONResponse({'detail': UNAUTHORIZED}, status_code=401,
                                    headers={'WWW-Authenticate': CHALLENGE})
            await response(scope, receive, send)
            return
        if scope['method'] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        await self._write(name, scope, receive, send)

    async def _write(self, name: str, scope: Scope, receive: Receive, send: Send) -> None:
        """A logged-in write, then its audit line with the answer's status — written after the
        answer, so a write the origin or host check refused (403 / 400) or no address took (404)
        is told from one that ran. An exception before any answer: 503 (``ServerErrorMiddleware``
        answers it); cut off before any answer (the client went away): ``-``."""
        answered: list[int] = []

        async def status_send(message) -> None:
            if message['type'] == 'http.response.start':
                answered.append(message['status'])
            await send(message)

        failed = False
        try:
            await self.app(scope, receive, status_send)
        except Exception:
            failed = True
            raise
        finally:
            status = answered[0] if answered else (503 if failed else '-')
            audit.info('웹 쓰기 요청: %s %s %s %s', name, scope['method'], _printable(scope['path']), status)

    def _stopping_with_the_app(self, send: Send) -> Send:
        """``send`` of the lifespan: the check threads stop before the app reports it stopped."""
        async def lifespan_send(message) -> None:
            if message['type'] in ('lifespan.shutdown.complete', 'lifespan.shutdown.failed'):
                self.close()
            await send(message)

        return lifespan_send

    def close(self) -> None:
        """Stop the check threads: a check still waiting is dropped, a running one is waited for
        (tens of milliseconds). The next check makes new threads."""
        threads, self._threads[0] = self._threads[0], None
        if threads is not None:
            threads.shutdown(wait=True, cancel_futures=True)

    async def _login(self, header: Optional[str], scope: Scope) -> Optional[str]:
        """The logged-in name, or None (after the failure wait when something wrong was sent).
        ``_Busy`` when the check cannot even wait for a thread."""
        if header is None:
            return None   # a browser's first request: no wait, it asks the user next
        credentials = access.basic_credentials(header)
        if credentials is None:
            return None   # no credentials (or too long to read): no password guessed, so no wait
        name, password = credentials
        # the name's length first: no name and password can be split another way into the same text
        key = hmac.new(self._secret, f'{len(name)}:{name}\0{password}'.encode('utf-8'), hashlib.sha256).digest()
        if key in self._passed:
            self._passed.move_to_end(key)
            return self._passed[key]
        stored = self.users.get(name)
        passed = await self._verify(password, stored if stored is not None else self._unknown)
        if passed and stored is not None:
            self._passed[key] = name
            while len(self._passed) > LOGIN_CACHE_SIZE:
                self._passed.popitem(last=False)
            return name
        client = scope.get('client')
        audit.warning('웹 로그인 실패: %s (%s)', name if access.valid_name(name) else '?',
                      _printable(str(client[0])) if client else '?')
        await _pause_after_failure(self.failure_delay)
        return None

    async def _verify(self, password: str, stored: access.PasswordHash) -> bool:
        """``access.verify`` on one of the check threads; ``_Busy`` when ``LOGIN_SLOTS +
        LOGIN_WAITING`` checks are counted already."""
        with self._counted_lock:
            if self._counted >= LOGIN_SLOTS + LOGIN_WAITING:
                raise _Busy
            self._counted += 1
        try:
            check = self._check_threads().submit(access.verify, password, stored)
        except BaseException:
            self._done()
            raise
        check.add_done_callback(self._done)
        return await asyncio.wrap_future(check)

    def _done(self, check: Optional[Future] = None) -> None:
        """A check is done with its thread (ended, failed or dropped before it started)."""
        with self._counted_lock:
            self._counted -= 1

    def _check_threads(self) -> ThreadPoolExecutor:
        if self._threads[0] is None:
            self._threads[0] = ThreadPoolExecutor(max_workers=LOGIN_SLOTS, thread_name_prefix=LOGIN_THREAD_NAME)
        return self._threads[0]


async def not_ready(request: Request, exc: NotReady) -> JSONResponse:
    """A feature could not prepare: 503 with its text, one warning line (no traceback)."""
    logger.warning('%s %s: %s', request.method, request.url.path, exc)
    return JSONResponse({'detail': str(exc)}, status_code=503)


async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Anything else: logged with its traceback, 503 with a fixed sentence."""
    logger.exception('Workspace request failed', exc_info=exc)
    return JSONResponse({'detail': UNEXPECTED}, status_code=503)


async def framed_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """``unexpected_error`` under the login: Starlette sends this answer outside every middleware
    (``ServerErrorMiddleware``), so the login's ``_framed`` never sees it."""
    response = await unexpected_error(request, exc)
    for name, value in FRAME_HEADERS:
        response.headers[name.decode('latin-1')] = value.decode('latin-1')
    return response


def health():
    return {'status': 'ok'}


def feature_router(feature: ModuleType) -> APIRouter:
    """The router of a feature window: ``feature.web_router()`` when the window has
    ``web_router``, else ``feature.router``."""
    web_router = getattr(feature, 'web_router', None)
    if web_router is not None:
        return web_router()
    return feature.router


def create_app(dist: Optional[PathLike] = None, *,
               allowed_hosts: Optional[Collection[str]] = None,
               own_origins: Optional[Collection[str]] = None,
               added_origins: Collection[access.Origin] = (),
               users: Optional[Mapping[str, access.PasswordHash]] = None) -> FastAPI:
    """The web app: common devices, error answers, ``/api/health``, the features in ``FEATURES``
    order (each by ``feature_router``), then the screen files from ``dist`` (default
    ``DEFAULT_DIST``). ``allowed_hosts`` (default ``ALLOWED_HOSTS``) and ``own_origins``
    (``host:port``, default ``ALLOWED_ORIGINS``) replace the lists; ``added_origins``
    (``access.origin_key`` keys) may write besides the own pages. With ``users`` (name → hash, not
    empty) the login runs first. Without any of these the app is the one of ``create_app()``.
    Reads no setting: the ``web`` command passes them in (``web.settings``)."""
    dist = Path(dist) if dist is not None else DEFAULT_DIST
    app = FastAPI(title=TITLE, docs_url=None, redoc_url=None)
    app.add_middleware(HostCheck, allowed_hosts=ALLOWED_HOSTS if allowed_hosts is None else allowed_hosts)
    app.middleware('http')(origin_check(ALLOWED_ORIGINS if own_origins is None else own_origins,
                                        added_origins))
    if users:
        app.add_middleware(BasicLogin, users=users)   # added last: runs first
    app.exception_handler(NotReady)(not_ready)
    app.exception_handler(Exception)(framed_unexpected_error if users else unexpected_error)
    app.get('/api/health')(health)
    for feature in FEATURES:
        app.include_router(feature_router(feature))
    _add_screen_files(app, dist)
    return app


def _add_screen_files(app: FastAPI, dist: Path) -> None:
    if dist.exists():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

    @app.get('/')
    def index():
        if not (dist / 'index.html').exists():
            raise HTTPException(503, BUILD_FIRST)
        return FileResponse(dist / 'index.html', headers={'Cache-Control': 'no-cache'})
