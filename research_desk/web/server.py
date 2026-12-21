"""The ``web`` command: ``python -m research_desk web [--view reports|market|review]`` (spec §5).

``register(subparsers)`` adds the command; parsing sets ``func=serve``. ``serve(args)`` re-reads
``.env`` when it starts, like every command (spec §7; each feature reads it again when it prepares),
then reads the web settings (``web.settings``: ``WEB_HOST``, ``WEB_PORT``, ``WEB_ALLOWED_HOSTS``,
``WEB_ALLOWED_ORIGINS``, ``WEB_AUTH_USERS``). Settings that would open the server to the outside
without a login, or any malformed item, refuse: one line ``웹 서버를 켜지 않았습니다. 이유: …`` on
stderr and 4, before uvicorn or the app is loaded. Otherwise it prints ``Research Desk:
<주소>/?view=<view>`` (default ``http://127.0.0.1:8520``; the loopback address for a bind to every
address), notes on stderr when the login is on (its audit lines then go to stderr), when the bind
is not loopback and for each plain-http added origin, then serves the app of
``app.create_app(**settings.app_options())`` on the host and port (``proxy_headers=False``: the
client address is the real peer, never ``X-Forwarded-For``) until it is stopped, and returns 0. A ``WEB_PORT`` that is not a port is a ValueError (exit 1). Without any ``WEB_*`` setting it is
the old command: ``127.0.0.1:8520``, no login. The view is the screen's own ``?view=`` (default
``reports``); it replaces the old entry points ``python -m langgraph_tagger.workspace`` /
``.analytics`` / ``.review_viewer``.

FastAPI, uvicorn and the app with its features (``app.py``) load only when the command runs:
``cli.py`` imports this module for every command, and ``python -m research_desk`` without a
command loads none of them (``tests/test_cli.py`` checks it). Running ``web`` needs the web
packages (``requirements-workspace.txt``), and so does running ``peers build``: it reads through
the reports feature's window, which loads FastAPI when the command runs.

``web --hash-password <이름>`` makes one login entry and serves nothing: it asks the password twice
without showing it (``getpass``; when the input is not a terminal, it reads two lines from it
instead, after a warning), refuses one shorter than 12 characters or longer than 1024 bytes in
UTF-8 (the login reads no longer one) or two that differ (one line on stderr, 1), prints exactly ``<이름>:<해시>`` on stdout and how to put it in ``WEB_AUTH_USERS`` on
stderr, and returns 0. A name outside ``[A-Za-z0-9._-]{1,32}`` is a usage error (2). It reads no
``.env`` and ends before FastAPI or uvicorn is imported (``web.access`` is standard library only).
"""
from __future__ import annotations

import argparse
import getpass
import sys

from research_desk.core import settings

HOST = '127.0.0.1'
PORT = 8520
VIEWS = ('reports', 'market', 'review')
DEFAULT_VIEW = 'reports'
DESCRIPTION = ('Research Desk 웹앱을 실행합니다(기본 127.0.0.1:8520 — WEB_HOST·WEB_PORT로 바꾸고, '
               '바깥에서 열려면 WEB_AUTH_USERS 로그인이 있어야 합니다).')

PASSWORD_PROMPT = '비밀번호: '
AGAIN_PROMPT = '비밀번호 확인: '
NOT_A_TERMINAL = '입력이 터미널이 아니어서 비밀번호를 입력에서 한 줄씩 읽습니다(화면에 보일 수 있습니다).'
TOO_SHORT = '비밀번호는 {chars}자 이상이어야 합니다. 아무것도 만들지 않았습니다.'
TOO_LONG = '비밀번호는 UTF-8로 {limit}바이트 이하여야 합니다(한글은 한 글자에 3바이트). 아무것도 만들지 않았습니다.'
HAS_NUL = '비밀번호에 NUL 문자(\\0)는 쓸 수 없습니다. 아무것도 만들지 않았습니다.'
DIFFERENT = '두 비밀번호가 다릅니다. 아무것도 만들지 않았습니다. 다시 실행하세요.'
NOT_READ = '비밀번호를 읽지 못했습니다. 아무것도 만들지 않았습니다.'
NOT_STARTED = '웹 서버를 켜지 않았습니다. 이유: '
LOGIN_ON = ('로그인을 켰습니다(사용자 {count}명). 브라우저가 이름과 비밀번호를 묻습니다. '
            'Basic 로그인은 비밀번호를 암호화하지 않으므로 다른 기기에서는 HTTPS 주소로만 들어오게 하세요.')
OPEN_BIND = ('주의: WEB_HOST={host} — 이 PC 밖에서도 암호화 없는 http로 이 서버에 닿을 수 있습니다. '
             '동료에게는 HTTPS 주소(터널·프록시)만 알려 주세요.')
PLAIN_HTTP_ORIGIN = ('주의: WEB_ALLOWED_ORIGINS의 {origin}은 암호화되지 않은 http입니다. '
                     '그 주소로 로그인하면 비밀번호가 그대로 오갑니다 — https로 바꾸세요.')
AUDIT_LOGGER = 'research_desk.web.audit'   # web.app's audit logger (app.py loads FastAPI)
AUDIT_HANDLER = '_research_desk_audit'
JOIN_HINT = ('위 한 줄을 .env의 WEB_AUTH_USERS에 넣으세요. 여러 명이면 쉼표로 이어 한 줄에 씁니다: '
             'WEB_AUTH_USERS=이름1:해시1,이름2:해시2 (WEB_AUTH_USERS= 줄을 두 번 쓰지 않습니다). '
             '고친 뒤 웹 서버를 다시 켭니다.')


def _login_name(text: str) -> str:
    """argparse type of ``--hash-password``: a login name, else a usage error."""
    from .access import NAME_RULE, valid_name

    if not valid_name(text):
        raise argparse.ArgumentTypeError(f'이름은 {NAME_RULE}여야 합니다')
    return text


def register(subparsers) -> argparse.ArgumentParser:
    """Add the ``web`` command to ``subparsers``; its namespace carries ``func=serve``."""
    parser = subparsers.add_parser('web', help=DESCRIPTION, description=DESCRIPTION)
    parser.add_argument('--view', choices=VIEWS, default=DEFAULT_VIEW,
                        help='처음 보여 줄 화면 (기본: reports)')
    parser.add_argument('--hash-password', metavar='이름', type=_login_name,
                        help='서버를 켜지 않고, 그 이름의 로그인 항목(이름:해시)을 만들어 출력합니다. '
                             '비밀번호는 화면에 보이지 않게 두 번 묻습니다')
    parser.set_defaults(func=serve)
    return parser


def _read_password(prompt: str) -> str:
    """One password: ``getpass`` on a terminal, else one line of the input (EOFError at its end)."""
    if sys.stdin is not None and sys.stdin.isatty():
        return getpass.getpass(prompt)
    print(prompt, end='', file=sys.stderr, flush=True)
    line = sys.stdin.readline() if sys.stdin is not None else ''
    if not line:
        raise EOFError
    return line.rstrip('\r\n')


def make_login_entry(name: str) -> int:
    """``web --hash-password <name>``: 0 with ``<name>:<해시>`` on stdout, or 1 with one line on
    stderr (too short, too long for the login to read, the two differ, nothing to read)."""
    from .access import MAX_PASSWORD_BYTES, MIN_PASSWORD_CHARS, hash_password

    if sys.stdin is None or not sys.stdin.isatty():
        print(NOT_A_TERMINAL, file=sys.stderr)
    try:
        password = _read_password(PASSWORD_PROMPT)
        if len(password) < MIN_PASSWORD_CHARS:
            print(TOO_SHORT.format(chars=MIN_PASSWORD_CHARS), file=sys.stderr)
            return 1
        if len(password.encode('utf-8')) > MAX_PASSWORD_BYTES:
            print(TOO_LONG.format(limit=MAX_PASSWORD_BYTES), file=sys.stderr)
            return 1
        if '\0' in password:
            print(HAS_NUL, file=sys.stderr)
            return 1
        again = _read_password(AGAIN_PROMPT)
    except EOFError:
        print(NOT_READ, file=sys.stderr)
        return 1
    if again != password:
        print(DIFFERENT, file=sys.stderr)
        return 1
    print(f'{name}:{hash_password(password)}', flush=True)
    print(JOIN_HINT, file=sys.stderr)
    return 0


def _show_audit_lines() -> None:
    """Send the login's audit lines (``web.app.AUDIT_LOGGER``) to stderr with their time, once."""
    import logging

    audit = logging.getLogger(AUDIT_LOGGER)
    audit.setLevel(logging.INFO)
    if not any(getattr(handler, AUDIT_HANDLER, False) for handler in audit.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        setattr(handler, AUDIT_HANDLER, True)
        audit.addHandler(handler)


def serve(args: argparse.Namespace) -> int:
    """Re-read ``.env``, read the web settings (``web.settings``), print the address, then serve the
    app on it until stopped; 0. Settings that must not start a server (``WebSettingsError``): one
    line on stderr, 4, nothing served. With ``--hash-password`` it only makes the login entry
    (``make_login_entry``)."""
    if args.hash_password is not None:
        return make_login_entry(args.hash_password)
    from . import settings as web_settings

    settings.load_env()
    try:
        chosen = web_settings.read()
    except web_settings.WebSettingsError as exc:
        print(f'{NOT_STARTED}{exc}', file=sys.stderr)
        return 4
    import uvicorn

    from .app import create_app

    print(f'Research Desk: {chosen.address}/?view={args.view}', flush=True)
    if chosen.login:
        print(LOGIN_ON.format(count=len(chosen.users)), file=sys.stderr)
        _show_audit_lines()
    if chosen.host not in web_settings.LOOPBACK_BINDS:
        print(OPEN_BIND.format(host=chosen.host), file=sys.stderr)
    for origin in chosen.plain_http_origins:
        print(PLAIN_HTTP_ORIGIN.format(origin=origin), file=sys.stderr)
    sys.stderr.flush()
    # proxy_headers off: uvicorn would otherwise take the client address from X-Forwarded-For
    # when the peer is 127.0.0.1 - a tunnel or proxy on this PC would let anyone write the
    # address the failed-login line shows. The line always shows the real peer.
    uvicorn.run(create_app(**chosen.app_options()), host=chosen.host, port=chosen.port, proxy_headers=False)
    return 0
