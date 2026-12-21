"""``python -m research_desk web --hash-password <이름>``: one login entry, no server.

- On a terminal the password is asked twice with ``getpass`` (nothing shown); when the input is
  not a terminal it is read as two lines after a warning on stderr.
- Success: stdout is exactly one line ``<이름>:<해시>``, which ``WEB_AUTH_USERS`` accepts and whose
  hash verifies the password; stderr says how to put several in one ``WEB_AUTH_USERS=`` line; 0.
- A password shorter than 12 characters or longer than 1024 bytes in UTF-8 (asked once; the
  login reads no longer one), two that differ, or nothing to read: one line on stderr, nothing on
  stdout, 1. A name outside ``[A-Za-z0-9._-]{1,32}``: usage error 2.
- It reads no ``.env`` and starts no server; in a fresh process it ends without importing FastAPI,
  uvicorn or the app. That process runs the real command, which is safe here: it returns before
  ``load_env()`` and touches neither a file nor the network.
"""
from __future__ import annotations

import getpass
import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn

import research_desk
from research_desk.cli import main
from research_desk.web import access, server

REPOSITORY = Path(research_desk.__file__).resolve().parent.parent
PASSWORD = 'correct horse battery'
HINT = 'WEB_AUTH_USERS=이름1:해시1,이름2:해시2'


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def no_server_no_dotenv(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('--hash-password must neither serve nor read .env')

    monkeypatch.setattr(uvicorn, 'run', refuse)
    monkeypatch.setattr(server.settings, 'load_env', refuse)


@pytest.fixture
def typed(monkeypatch) -> SimpleNamespace:
    """A terminal: ``getpass`` answers from ``answers``; the prompts it got are kept in ``asked``."""
    typed = SimpleNamespace(answers=[], asked=[])

    def fake_getpass(prompt='Password: ', stream=None):
        typed.asked.append(prompt)
        return typed.answers.pop(0)

    monkeypatch.setattr(sys, 'stdin', Terminal())
    monkeypatch.setattr(getpass, 'getpass', fake_getpass)
    return typed


def entry_of(out: str) -> tuple[str, access.PasswordHash]:
    assert out.endswith('\n') and out.count('\n') == 1   # exactly one line
    [(name, stored)] = access.parse_users(out.strip()).items()
    return name, stored


def test_on_a_terminal_the_password_is_asked_twice_and_one_entry_is_printed(typed, capsys):
    typed.answers.extend([PASSWORD, PASSWORD])
    assert main(['web', '--hash-password', 'kim.lee']) == 0
    out, err = capsys.readouterr()
    name, stored = entry_of(out)
    assert name == 'kim.lee'
    assert access.verify(PASSWORD, stored)
    assert out.startswith('kim.lee:scrypt.16384.8.1.')
    assert typed.asked == ['비밀번호: ', '비밀번호 확인: ']
    assert HINT in err and PASSWORD not in err and '터미널' not in err


def test_each_run_makes_a_new_salt(typed, capsys):
    typed.answers.extend([PASSWORD] * 4)
    assert main(['web', '--hash-password', 'kim']) == 0
    first = capsys.readouterr().out
    assert main(['web', '--hash-password', 'kim']) == 0
    second = capsys.readouterr().out
    assert first != second
    assert access.verify(PASSWORD, entry_of(second)[1])


def test_two_entries_joined_by_a_comma_are_two_users(typed, capsys):
    typed.answers.extend([PASSWORD, PASSWORD, 'another long password', 'another long password'])
    main(['web', '--hash-password', 'kim'])
    main(['web', '--hash-password', 'lee'])
    kim, lee = capsys.readouterr().out.splitlines()
    users = access.parse_users(f'{kim},{lee}')
    assert list(users) == ['kim', 'lee']
    assert access.verify('another long password', users['lee'])


def test_a_short_password_is_refused_before_it_is_asked_again(typed, capsys):
    typed.answers.extend(['short-pw-11', 'short-pw-11'])
    assert main(['web', '--hash-password', 'kim']) == 1
    assert capsys.readouterr() == ('', '비밀번호는 12자 이상이어야 합니다. 아무것도 만들지 않았습니다.\n')
    assert typed.asked == ['비밀번호: ']


@pytest.mark.parametrize('password', ['p' * 1025, '비밀번호' * 86], ids=['1025 ascii bytes', '1032 hangul bytes'])
def test_a_password_over_1024_bytes_is_refused_before_it_is_asked_again(typed, capsys, password):
    """The login reads no password over 1024 bytes, so such an entry could never log in."""
    typed.answers.extend([password, password])
    assert main(['web', '--hash-password', 'kim']) == 1
    assert capsys.readouterr() == ('', '비밀번호는 UTF-8로 1024바이트 이하여야 합니다(한글은 한 글자에 3바이트). '
                                       '아무것도 만들지 않았습니다.\n')
    assert typed.asked == ['비밀번호: ']


def test_a_password_with_a_nul_is_refused_before_it_is_asked_again(typed, capsys):
    """A NUL is no character anyone types; refused so no entry can hold one."""
    typed.answers.extend(['long password\0part', 'long password\0part'])
    assert main(['web', '--hash-password', 'kim']) == 1
    assert capsys.readouterr() == ('', '비밀번호에 NUL 문자(\\0)는 쓸 수 없습니다. 아무것도 만들지 않았습니다.\n')
    assert typed.asked == ['비밀번호: ']


def test_1024_bytes_are_allowed(typed, capsys):
    password = '가' * 340 + 'pppp'   # 1024 bytes
    typed.answers.extend([password, password])
    assert main(['web', '--hash-password', 'kim']) == 0
    assert access.verify(password, entry_of(capsys.readouterr().out)[1])


def test_twelve_characters_are_enough(typed, capsys):
    typed.answers.extend(['x' * 12, 'x' * 12])
    assert main(['web', '--hash-password', 'kim']) == 0
    assert access.verify('x' * 12, entry_of(capsys.readouterr().out)[1])


def test_two_different_passwords_are_refused(typed, capsys):
    typed.answers.extend([PASSWORD, PASSWORD + '!'])
    assert main(['web', '--hash-password', 'kim']) == 1
    assert capsys.readouterr() == ('', '두 비밀번호가 다릅니다. 아무것도 만들지 않았습니다. 다시 실행하세요.\n')


def test_without_a_terminal_two_lines_of_the_input_are_read(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'stdin', io.StringIO(f'{PASSWORD}\r\n{PASSWORD}\n'))
    monkeypatch.setattr(getpass, 'getpass', lambda *args, **kwargs: pytest.fail('no getpass without a terminal'))
    assert main(['web', '--hash-password', 'kim']) == 0
    out, err = capsys.readouterr()
    assert access.verify(PASSWORD, entry_of(out)[1])
    assert err.startswith('입력이 터미널이 아니어서 비밀번호를 입력에서 한 줄씩 읽습니다')
    assert PASSWORD not in err


@pytest.mark.parametrize('given', ['', f'{PASSWORD}\n'], ids=['nothing', 'one line'])
def test_nothing_left_to_read_is_refused(monkeypatch, capsys, given):
    monkeypatch.setattr(sys, 'stdin', io.StringIO(given))
    assert main(['web', '--hash-password', 'kim']) == 1
    out, err = capsys.readouterr()
    assert out == ''
    assert err.endswith('비밀번호를 읽지 못했습니다. 아무것도 만들지 않았습니다.\n')


@pytest.mark.parametrize('name', ['', 'kim lee', 'kim:lee', 'kim,lee', '김', 'x' * 33])
def test_a_bad_name_is_a_usage_error(name, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(['web', '--hash-password', name])
    assert excinfo.value.code == 2
    out, err = capsys.readouterr()
    assert out == ''
    assert err.startswith('usage: research_desk web')
    assert '이름은 영문·숫자·.·_·- 1~32자여야 합니다' in err


def test_the_help_shows_the_option(capsys):
    with pytest.raises(SystemExit):
        main(['web', '--help'])
    assert '--hash-password 이름' in capsys.readouterr().out


def test_in_a_fresh_process_it_ends_without_loading_the_web_packages():
    environment = dict(os.environ, PYTHONIOENCODING='utf-8')
    result = subprocess.run(
        [sys.executable, '-X', 'importtime', '-m', 'research_desk', 'web', '--hash-password', 'kim'],
        cwd=REPOSITORY, env=environment, input=f'{PASSWORD}\n{PASSWORD}\n', capture_output=True,
        text=True, encoding='utf-8', timeout=300)
    assert result.returncode == 0, result.stderr
    name, stored = entry_of(result.stdout)
    assert name == 'kim' and access.verify(PASSWORD, stored)
    assert HINT in result.stderr and PASSWORD not in result.stderr
    imported = {line.rsplit('|', 1)[-1].strip() for line in result.stderr.splitlines()
                if line.startswith('import time:')}
    assert {'research_desk.web.server', 'research_desk.web.access'} <= imported
    assert not {name for name in imported for heavy in ('fastapi', 'uvicorn', 'starlette', 'research_desk.web.app')
                if name == heavy or name.startswith(heavy + '.')}
