"""The web command's own settings (웹 설정): where it listens and who may come in.

``read()`` reads them when ``web`` starts, after ``core.settings.load_env()``: never at import, and
never in ``create_app()`` (the command passes the values in). An empty value counts as unset.

| 이름 | 뜻 | 기본 |
|---|---|---|
| ``WEB_HOST`` | the address to bind (``127.0.0.1``, ``0.0.0.0``, ``::1`` …) | ``127.0.0.1`` |
| ``WEB_PORT`` | the port, 1–65535 | ``8520`` |
| ``WEB_ALLOWED_HOSTS`` | more ``Host`` names to accept, comma-separated (``desk.example.com``) | none |
| ``WEB_ALLOWED_ORIGINS`` | more origins that may write, comma-separated, ``https://host[:port]`` | none |
| ``WEB_AUTH_USERS`` | login entries ``이름:해시``, comma-separated (``web --hash-password``) | none: no login |

Closed by default: without users, a ``WEB_HOST`` that is not loopback (``127.0.0.1``, ``localhost``,
``::1``), any added host or any added origin refuses to start (``WebSettingsError``: the command
prints one Korean line and returns 4). A tunnel or proxy in front of a loopback server reaches it
through an added host, so it counts as outside too.

Every item is checked when the server starts: each ``WEB_AUTH_USERS`` entry (``access.parse_users``),
each host (``access.valid_host``: a name or an IP, an IPv6 one in brackets without a zone; ``*``
refused — it would let any host in), each origin (``access.origin_key``: port 1–65535, nothing
after it, its host by the same rule; ``*`` refused); an empty item between commas is refused. A
``WEB_HOST`` IPv6 address with a zone (``fe80::1%eth0``) is refused too. The
first problem is the reason, naming the variable and the item's position, never a hash.
``WEB_PORT`` that is not a whole number from 1 to 65535 is a ValueError (a Python error, exit 1),
like every other number setting.

What the app then accepts (``WebSettings.app_options()``):
- hosts: ``127.0.0.1``, ``localhost``, ``testserver`` (the test client), ``[::1]``, then the added
  ones;
- own origins (``host:port``, written over ``http`` or ``https``): ``127.0.0.1``, ``localhost`` and
  ``[::1]`` on the real port, and — only without users — the frontend dev server
  ``127.0.0.1:5173``, ``localhost:5173`` (a developer's page on this PC, never with a login on);
- added origins, compared scheme, host and port;
- the users (login on when there is one).
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Mapping, Optional

from research_desk.core import settings

from . import access

DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8520
LOOPBACK_BINDS = ('127.0.0.1', 'localhost', '::1')
LOCAL_HOSTS = ('127.0.0.1', 'localhost', 'testserver', '[::1]')
OWN_PAGE_HOSTS = ('127.0.0.1', 'localhost', '[::1]')
DEV_SERVER_ORIGINS = ('127.0.0.1:5173', 'localhost:5173')
LOOPBACK_ORIGIN_HOSTS = ('127.0.0.1', 'localhost', '::1')
WILDCARD_BINDS = {'0.0.0.0': '127.0.0.1', '::': '::1'}

BIND_NAME = re.compile(r'[A-Za-z0-9_.-]+')
DIGITS = re.compile(r'[0-9]+')

CLOSED = ('로그인 사용자(WEB_AUTH_USERS) 없이 바깥에서 열 수 있게 설정했습니다({why}). '
          'python -m research_desk web --hash-password <이름>으로 사용자를 만들어 WEB_AUTH_USERS에 넣거나, '
          '그 설정을 지우세요')
BAD_BIND = 'WEB_HOST는 묶을 주소 하나여야 합니다(예: 127.0.0.1, 0.0.0.0 — http://·포트·대괄호 없이)'


class WebSettingsError(Exception):
    """The web settings refuse to start the server. ``str()`` is the Korean reason."""


@dataclass(frozen=True)
class WebSettings:
    host: str
    port: int
    allowed_hosts: tuple[str, ...]
    own_origins: tuple[str, ...]
    added_origins: frozenset
    users: Mapping[str, access.PasswordHash] = field(repr=False)

    @property
    def login(self) -> bool:
        return bool(self.users)

    @property
    def address(self) -> str:
        """``http://<host>:<port>`` to open on this PC: the bound address (an IPv6 one in
        brackets), or the loopback one for a bind to every address (``0.0.0.0`` → ``127.0.0.1``,
        ``::`` or any other spelling of it, ``0:0:0:0:0:0:0:0`` → ``[::1]``)."""
        host = WILDCARD_BINDS.get(self.host, self.host)
        try:
            if ipaddress.ip_address(host).is_unspecified:
                host = WILDCARD_BINDS['::'] if ':' in host else WILDCARD_BINDS['0.0.0.0']
        except ValueError:
            pass   # a name
        host = f'[{host}]' if ':' in host else host
        return f'http://{host}:{self.port}'

    @property
    def plain_http_origins(self) -> list[str]:
        """The added origins that are plain HTTP to a host other than this PC."""
        shown = []
        for scheme, host, port in sorted(self.added_origins):
            if scheme == 'http' and host not in LOOPBACK_ORIGIN_HOSTS:
                host = f'[{host}]' if ':' in host else host
                shown.append(f'http://{host}' + ('' if port == 80 else f':{port}'))
        return shown

    def app_options(self) -> dict:
        """The keyword arguments of ``create_app``."""
        return {'allowed_hosts': self.allowed_hosts, 'own_origins': self.own_origins,
                'added_origins': self.added_origins, 'users': self.users}


def _bindable(host: str) -> bool:
    """A name or IPv4 address, or an IPv6 address without brackets and without a zone."""
    if ':' not in host:
        return bool(BIND_NAME.fullmatch(host))
    if '%' in host:
        return False
    try:
        ipaddress.IPv6Address(host)
    except ValueError:
        return False
    return True


def _host_item(host: str) -> bool:
    """A host name or IPv4 address, or an IPv6 address in brackets without a zone (as a ``Host``
    header has it): ``access.valid_host``, the same rule as an origin's host."""
    return access.valid_host(host)


def _items(name: str, raw: Optional[str], what: str) -> list[str]:
    """The comma-separated items of ``raw``, trimmed; ``*`` or an empty item refused."""
    if raw is None or not raw.strip():
        return []
    items = []
    for position, item in enumerate(raw.split(','), start=1):
        item = item.strip()
        if not item:
            raise WebSettingsError(f'{name}의 {position}번째 항목이 비어 있습니다(쉼표를 확인하세요)')
        if '*' in item:
            raise WebSettingsError(f'{name}에 *(모든 {what} 허용)는 쓸 수 없습니다')
        items.append(item)
    return items


def parse_hosts(raw: Optional[str]) -> tuple[str, ...]:
    """The hosts of ``WEB_ALLOWED_HOSTS``, in lower case."""
    hosts: list[str] = []
    for position, item in enumerate(_items('WEB_ALLOWED_HOSTS', raw, '호스트'), start=1):
        host = item.lower()
        if not _host_item(host):
            raise WebSettingsError(f'WEB_ALLOWED_HOSTS의 {position}번째 항목은 호스트 이름이나 IP 주소 하나여야 '
                                   '합니다(http://·포트·경로 없이, IPv6는 [::1]처럼 대괄호 안에)')
        if host not in hosts:
            hosts.append(host)
    return tuple(hosts)


def parse_origins(raw: Optional[str]) -> frozenset:
    """The origins of ``WEB_ALLOWED_ORIGINS`` as ``access.origin_key`` keys."""
    origins = set()
    for position, item in enumerate(_items('WEB_ALLOWED_ORIGINS', raw, '출처'), start=1):
        key = access.origin_key(item)
        if key is None:
            raise WebSettingsError(f'WEB_ALLOWED_ORIGINS의 {position}번째 항목은 https://호스트[:포트] '
                                   '모양이어야 합니다(경로 없이)')
        origins.add(key)
    return frozenset(origins)


def build(*, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, allowed_hosts: Optional[str] = None,
          allowed_origins: Optional[str] = None, auth_users: Optional[str] = None) -> WebSettings:
    """The settings from their raw values; WebSettingsError when they must not start a server."""
    if not _bindable(host):
        raise WebSettingsError(BAD_BIND)
    try:
        users = access.parse_users(auth_users)
    except access.LoginEntryError as exc:
        raise WebSettingsError(str(exc)) from None
    added_hosts = parse_hosts(allowed_hosts)
    added_origins = parse_origins(allowed_origins)
    outside = []
    if host not in LOOPBACK_BINDS:
        outside.append('WEB_HOST가 루프백 주소가 아님')
    if added_hosts:
        outside.append('WEB_ALLOWED_HOSTS가 있음')
    if added_origins:
        outside.append('WEB_ALLOWED_ORIGINS가 있음')
    if outside and not users:
        raise WebSettingsError(CLOSED.format(why=', '.join(outside)))
    hosts = tuple(dict.fromkeys(LOCAL_HOSTS + added_hosts))
    # the frontend dev server is a developer's page on this PC: an own page only without a login
    dev_server = [] if users else list(DEV_SERVER_ORIGINS)
    own = tuple(dict.fromkeys([f'{page}:{port}' for page in OWN_PAGE_HOSTS] + dev_server))
    return WebSettings(host=host, port=port, allowed_hosts=hosts, own_origins=own,
                       added_origins=added_origins, users=users)


def _text(name: str) -> Optional[str]:
    value = settings.optional(name)
    return value.strip() if value and value.strip() else None


def _port() -> int:
    raw = _text('WEB_PORT')
    if raw is None:
        return DEFAULT_PORT
    if not DIGITS.fullmatch(raw):
        raise ValueError(f'WEB_PORT must be an integer, got {raw!r}')
    port = int(raw)
    if not 1 <= port <= 65535:
        raise ValueError(f'WEB_PORT must be from 1 to 65535, got {port}')
    return port


def read() -> WebSettings:
    """The web settings of the process environment (call ``core.settings.load_env()`` first)."""
    return build(host=_text('WEB_HOST') or DEFAULT_HOST, port=_port(),
                 allowed_hosts=_text('WEB_ALLOWED_HOSTS'), allowed_origins=_text('WEB_ALLOWED_ORIGINS'),
                 auth_users=_text('WEB_AUTH_USERS'))
