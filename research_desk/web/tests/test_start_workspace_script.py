"""scripts/start-workspace.ps1: build the screen, then run ``python -m research_desk web``.

Windows PowerShell 5.1. It moves to the repository folder, builds the frontend unless
``-SkipBuild``, runs ``<python> -m research_desk web`` (``-Python``, else the repository's
``.venv``) and ends with that command's exit code: 0 when the server stopped, 4 when it refused to
start (a login-less opening, a bad web setting), 1 for a ``WEB_PORT`` that is not a port — a
scheduler or a wrapper sees the refusal. A missing python or a failed build is an exception (1).
The file stays ASCII (Windows PowerShell 5.1 reads a BOM-less script in the system code page; a
Korean line would need a BOM, docs/standards.md).

The python it runs here is a stand-in batch file that records its arguments and folder, writes a
line on stderr (as the real command does: uvicorn logs there, a refusal is one stderr line) and
exits with the code the test asks for: the real command would read the real .env. ``-SkipBuild``
always, so no npm runs. Before PowerShell starts, the test checks that the script takes
``-Python`` and refuses unknown parameters (``[CmdletBinding()]``) — a script without them puts
``-Python <fake>`` in ``$args`` and runs the real ``.venv`` server, which a test must never start.
As a second guard the run's environment opens on ``0.0.0.0`` without users, so a real ``web``
command that is reached anyway refuses to start (4) instead of serving.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import research_desk

REPOSITORY = Path(research_desk.__file__).resolve().parent.parent
SCRIPT = REPOSITORY / 'scripts' / 'start-workspace.ps1'
POWERSHELL = shutil.which('powershell')
needs_powershell = pytest.mark.skipif(POWERSHELL is None, reason='Windows PowerShell is not on this PC')

FAKE_PYTHON = ('@echo off\r\n'
               '>>"%~dp0args.txt" echo %*\r\n'
               '>>"%~dp0cwd.txt" cd\r\n'
               'echo the web command wrote this on stderr 1>&2\r\n'
               'exit /b %FAKE_WEB_EXIT%\r\n')


def fake_python(tmp_path: Path) -> Path:
    fake = tmp_path / 'python.cmd'
    fake.write_text(FAKE_PYTHON, encoding='ascii')
    return fake


def takes_a_python(text: str) -> bool:
    """Whether the script takes ``-Python`` and refuses a parameter it does not know."""
    return '[CmdletBinding()]' in text and '[string]$Python' in text


def run_script(tmp_path: Path, python: Path, web_exit: int = 0, *more: str) -> subprocess.CompletedProcess:
    if not takes_a_python(SCRIPT.read_bytes().decode('utf-8-sig')):
        pytest.fail('start-workspace.ps1 has no -Python parameter: it would run the real .venv server')
    # a real web command reached anyway refuses at once (0.0.0.0 without users), never serves
    environment = dict(os.environ, FAKE_WEB_EXIT=str(web_exit), WEB_HOST='0.0.0.0', WEB_AUTH_USERS='')
    return subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT),
                           '-SkipBuild', '-Python', str(python), *more],
                          cwd=tmp_path, env=environment, capture_output=True, timeout=120)


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def test_the_script_is_ascii_or_utf8_with_a_bom_and_runs_the_web_command():
    data = SCRIPT.read_bytes()
    assert data.isascii() or data.startswith(b'\xef\xbb\xbf')
    text = data.decode('utf-8-sig')
    assert '-m research_desk web' in text
    assert 'exit $webExit' in text
    assert takes_a_python(text)


@needs_powershell
@pytest.mark.parametrize('web_exit', [0, 1, 4])
def test_the_script_ends_with_the_web_commands_exit_code(tmp_path, web_exit):
    result = run_script(tmp_path, fake_python(tmp_path), web_exit)
    printed = (result.stdout + result.stderr).decode('utf-8', errors='replace')
    assert result.returncode == web_exit, printed
    assert (tmp_path / 'args.txt').read_text(encoding='ascii').splitlines() == ['-m research_desk web']
    [folder] = (tmp_path / 'cwd.txt').read_text(encoding='mbcs').splitlines()
    assert same_folder(Path(folder.strip()), REPOSITORY)


@needs_powershell
def test_an_unknown_parameter_is_refused_before_anything_runs(tmp_path):
    result = run_script(tmp_path, fake_python(tmp_path), 0, '-Port', '9000')
    assert result.returncode == 1
    assert not (tmp_path / 'args.txt').exists()


@needs_powershell
def test_without_a_python_the_script_runs_nothing_and_fails(tmp_path):
    result = run_script(tmp_path, tmp_path / 'missing' / 'python.exe')
    assert result.returncode == 1
    assert not (tmp_path / 'args.txt').exists()
