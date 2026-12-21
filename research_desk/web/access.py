"""Who may come in (접근 규칙): the login entries of ``WEB_AUTH_USERS`` and the Basic header.

Standard library only, and no FastAPI: the ``web`` command reads this before it loads the app, and
``web --hash-password`` uses nothing else.

- A login entry is ``<이름>:<해시>``. The name is ``[A-Za-z0-9._-]{1,32}``. The hash has no ``$``
  (so neither PowerShell nor a shell expands it inside ``.env`` or a command line):
  ``scrypt.16384.8.1.<salt: 32 hex>.<key: 64 hex>`` — ``hashlib.scrypt`` with the fixed parameters
  n=16384, r=8, p=1, a 16-byte salt and a 32-byte key (16 MiB of memory per check, ``maxmem`` set
  to 64 MiB). Any other shape or parameter is refused; there is no plain text password anywhere.
- ``verify(password, stored)`` derives the key again and compares with ``hmac.compare_digest``. It
  is slow on purpose (tens of milliseconds): the web assembly runs it off the event loop.
- ``parse_users(raw)`` reads the whole ``WEB_AUTH_USERS`` value at start-up and refuses the first
  bad item with a Korean reason that names its position, never its hash.
- ``basic_credentials(header)``: the ``(name, password)`` of an ``Authorization: Basic …`` header
  (UTF-8, as the challenge asks), or None when it is not one — and when the header is over
  ``MAX_AUTHORIZATION_BYTES`` (4096, refused before it is decoded) or the password over
  ``MAX_PASSWORD_BYTES`` (1024 in UTF-8, refused before any HMAC or scrypt). ``web
  --hash-password`` refuses such a password too, so every entry can log in.
- ``origin_key(text)``: an origin ``scheme://host[:port]`` as ``(scheme, host, port)`` — scheme and
  host in lower case, the default port (http 80, https 443) filled in, an IPv6 host without its
  brackets — or None when it is not one (another scheme, a path, a query, a user, ``null``, a
  port outside 1–65535, a ``:`` with no port, a ``?`` or ``#`` anywhere, anything but printable
  ASCII, a host ``valid_host`` refuses). Both the added origins of ``WEB_ALLOWED_ORIGINS`` and a
  request's ``Origin`` go through it, so they compare scheme and all: ``https://desk.example.com``
  is not ``http://desk.example.com``, and is ``https://desk.example.com:443``.
- ``valid_host(host)``: the one host rule (lower case) of ``WEB_ALLOWED_HOSTS`` and of an origin's
  host — a name or IPv4 address (letters, digits, ``_ . -``, not starting or ending with ``.`` or
  ``-``: no space, no trailing dot) or an IPv6 address in brackets without a zone (``%eth0``).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import re
import secrets
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
KEY_BYTES = 32
SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
MIN_PASSWORD_CHARS = 12
MAX_PASSWORD_BYTES = 1024          # UTF-8; a longer one is never hashed nor checked
MAX_AUTHORIZATION_BYTES = 4096     # an Authorization header longer than this is not read at all

NAME_PATTERN = re.compile(r'[A-Za-z0-9._-]{1,32}')
HASH_PATTERN = re.compile(r'scrypt\.([0-9]+)\.([0-9]+)\.([0-9]+)\.([0-9a-f]{32})\.([0-9a-f]{64})')
PARAMETERS = (str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P))

USERS = 'WEB_AUTH_USERS'
NAME_RULE = '영문·숫자·.·_·- 1~32자'


class LoginEntryError(ValueError):
    """A login entry that cannot be used. ``str()`` is a Korean reason without the hash."""


@dataclass(frozen=True)
class PasswordHash:
    """A stored password: the scrypt salt and the derived key."""
    salt: bytes
    key: bytes


def valid_name(name: str) -> bool:
    return NAME_PATTERN.fullmatch(name) is not None


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                          maxmem=SCRYPT_MAXMEM, dklen=KEY_BYTES)


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """The hash text of ``password`` (a new random salt unless one is given)."""
    salt = secrets.token_bytes(SALT_BYTES) if salt is None else salt
    return f'scrypt.{SCRYPT_N}.{SCRYPT_R}.{SCRYPT_P}.{salt.hex()}.{_derive(password, salt).hex()}'


def parse_hash(text: str) -> PasswordHash:
    """The salt and key of a hash text; LoginEntryError when its shape or parameters differ."""
    match = HASH_PATTERN.fullmatch(text)
    if match is None:
        raise LoginEntryError(f'해시가 web --hash-password로 만든 모양(scrypt.{SCRYPT_N}.{SCRYPT_R}.{SCRYPT_P}.…)이 아닙니다')
    if match.groups()[:3] != PARAMETERS:
        raise LoginEntryError(f'해시의 매개변수가 정해진 값(scrypt.{SCRYPT_N}.{SCRYPT_R}.{SCRYPT_P})과 다릅니다')
    return PasswordHash(salt=bytes.fromhex(match[4]), key=bytes.fromhex(match[5]))


def verify(password: str, stored: PasswordHash) -> bool:
    """Whether ``password`` derives ``stored.key`` (constant-time comparison). Slow on purpose."""
    return hmac.compare_digest(_derive(password, stored.salt), stored.key)


def dummy_hash() -> PasswordHash:
    """A random hash no password matches: checked for an unknown name, so that an unknown name
    costs the same work as a known one."""
    return PasswordHash(salt=secrets.token_bytes(SALT_BYTES), key=secrets.token_bytes(KEY_BYTES))


def parse_users(raw: Optional[str]) -> dict[str, PasswordHash]:
    """The users of a ``WEB_AUTH_USERS`` value: ``이름:해시`` items joined by commas. Unset, empty
    or blank: no users. Any bad item (empty, not ``이름:해시``, a bad name, a bad hash or weak
    parameters, a name given twice) raises LoginEntryError naming its position."""
    if raw is None or not raw.strip():
        return {}
    users: dict[str, PasswordHash] = {}
    positions: dict[str, int] = {}
    for position, item in enumerate(raw.split(','), start=1):
        where = f'{USERS}의 {position}번째 항목'
        item = item.strip()
        if not item:
            raise LoginEntryError(f'{where}이 비어 있습니다(쉼표를 확인하세요)')
        parts = item.split(':')
        if len(parts) != 2:
            raise LoginEntryError(f"{where}이 '이름:해시' 모양이 아닙니다")
        name, text = parts
        if not valid_name(name):
            raise LoginEntryError(f'{where}의 이름은 {NAME_RULE}여야 합니다')
        try:
            stored = parse_hash(text)
        except LoginEntryError as exc:
            raise LoginEntryError(f'{where}의 {exc}') from None
        if name in users:
            raise LoginEntryError(f'{where}의 이름이 {positions[name]}번째 항목과 같습니다')
        users[name] = stored
        positions[name] = position
    return users


def basic_credentials(header: str) -> Optional[tuple[str, str]]:
    """``(name, password)`` of an ``Authorization: Basic <base64>`` header, the scheme in any case
    and the text in UTF-8; None when the header is anything else, is longer than
    ``MAX_AUTHORIZATION_BYTES`` (looked at first, before anything is decoded — a header arrives in
    Latin-1, one character per byte) or holds a password over ``MAX_PASSWORD_BYTES`` in UTF-8."""
    if len(header) > MAX_AUTHORIZATION_BYTES:
        return None
    scheme, _, token = header.strip().partition(' ')
    if scheme.lower() != 'basic':
        return None
    try:
        text = base64.b64decode(token.strip(), validate=True).decode('utf-8')
    except (binascii.Error, ValueError):
        return None
    name, colon, password = text.partition(':')
    if not colon or len(password.encode('utf-8')) > MAX_PASSWORD_BYTES:
        return None
    return name, password


DEFAULT_PORTS = {'http': 80, 'https': 443}
Origin = tuple[str, str, int]
HOST_NAME = re.compile(r'[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?')
ORIGIN_TEXT = re.compile(r'[!-~]+')   # printable ASCII, no space


def valid_host(host: str) -> bool:
    """A host as a ``Host`` header or an origin has it, in lower case: a name or IPv4 address, or
    an IPv6 address in brackets — no zone (``[fe80::1%eth0]``): a zone names this PC's own network
    card and means nothing to another machine."""
    if host.startswith('[') and host.endswith(']'):
        inner = host[1:-1]
        if '%' in inner:
            return False
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            return False
        return True
    return bool(HOST_NAME.fullmatch(host))


def origin_key(text: str) -> Optional[Origin]:
    """``(scheme, host, port)`` of an origin ``http(s)://host[:port]`` (a ``/`` alone after it is
    allowed), or None when ``text`` is anything else. Never raises."""
    text = text.strip()
    if not ORIGIN_TEXT.fullmatch(text) or '?' in text or '#' in text:
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname or parts.netloc.endswith(':'):
        return None
    if parts.username is not None or parts.path not in ('', '/'):
        return None
    if port is not None and not 1 <= port <= 65535:
        return None
    host = parts.hostname
    if not valid_host(f'[{host}]' if ':' in host else host):
        return None
    return scheme, host, DEFAULT_PORTS[scheme] if port is None else port
