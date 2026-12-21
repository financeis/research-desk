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
always, so no npm runs.

Two guards keep the real server from starting:
- Before PowerShell starts, ``python_is_wired`` reads the script's code (comments taken out): it
  opens with ``[CmdletBinding()]`` and a ``param`` block declaring ``[string]$Python``, and the one
  line that runs ``-m research_desk web`` calls a variable that is set from ``$Python`` when it is
  given and checked to be a file. A script that does not use ``-Python`` (or puts it in ``$args``:
  no ``[CmdletBinding()]``) would run the real ``.venv`` server, which a test must never start;
  the check fails the test without running it. The doctored copies below show the check and the
  script's behaviour agree: each runs from a temporary folder (its own project root, with no
  ``.venv``), so even a doctored script can never reach this PC's interpreter.
- The run's environment holds ``BACKSTOP``: a ``WEB_HOST`` that is not an address to bind and a
  ``WEB_AUTH_USERS`` that is not a login entry. Both are non-empty and can never be valid, so a real
  ``web`` command reached anyway refuses to start (4) whatever the real .env says (it never
  overrides a variable that is set) and even if an empty value were lost on the way.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import uvicorn

import research_desk
from research_desk.web import access
from research_desk.web import settings as web_settings
from research_desk.web.server import register, serve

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


# a real web command reached anyway refuses at once: neither value can ever start a server
BACKSTOP = {'WEB_HOST': 'http://refuse-to-start', 'WEB_AUTH_USERS': 'refuse-to-start'}


def code_of(text: str) -> str:
    """The script without its comments (``# …`` to the end of the line, ``<# … #>``), strings kept."""
    code, i = [], 0
    while i < len(text):
        if text.startswith('<#', i):
            end = text.find('#>', i + 2)
            i = len(text) if end < 0 else end + 2
        elif text[i] == '#' and (i == 0 or text[i - 1] in ' \t\r\n;({'):
            end = text.find('\n', i)
            i = len(text) if end < 0 else end
        elif text[i] in '\'"':
            quote, j = text[i], i + 1
            while j < len(text):
                if text[j] == '`' and quote == '"':
                    j += 2
                elif text[j] == quote and text[j + 1:j + 2] == quote:
                    j += 2                      # a doubled quote stays inside the string
                elif text[j] == quote:
                    break
                else:
                    j += 1
            code.append(text[i:j + 1])
            i = j + 1
        else:
            code.append(text[i])
            i += 1
    return ''.join(code)


def python_is_wired(text: str) -> bool:
    """Whether the script refuses a parameter it does not know and runs the ``-Python`` it is given.

    In the code (comments out, spaces squeezed, names in any case as PowerShell reads them): it
    opens with ``[CmdletBinding()]`` and ``param(…)`` declaring ``[string]$Python``; exactly one
    line runs ``-m research_desk web``, as ``& $<var> -m research_desk web``; ``$<var>`` is set in
    exactly two places, ``if ($Python) { $<var> = $Python } else { $<var> = … }``; the script
    throws unless ``Test-Path -LiteralPath $<var> -PathType Leaf``, before the run; ``$Python`` is
    never set again."""
    code = re.sub(r'\s+', ' ', code_of(text)).strip()
    flags = re.IGNORECASE
    head = re.match(r'\[CmdletBinding\(\)\] ?param ?\((?P<params>[^)]*)\)', code, flags)
    if not head or not re.search(r'\[string\] ?\$Python\b', head['params'], flags):
        return False
    runs = re.findall(r'(\S+) -m research_desk web\b', code, flags)
    run = re.search(r'& ?\$(?P<var>\w+) -m research_desk web\b', code, flags)
    if len(runs) != 1 or not run or run['var'].lower() == 'python':
        return False
    var = re.escape(run['var'])
    sets = [m.start() for m in re.finditer(rf'\${var} ?=(?!=)', code, flags)]
    wiring = re.search(rf'if ?\( ?\$Python ?\) ?\{{ ?\${var} ?= ?\$Python ?\}} ?else ?\{{ ?\${var} ?=[^}}]*\}}',
                       code, flags)
    check = re.search(rf'if ?\( ?-not ?\( ?Test-Path -LiteralPath \${var} -PathType Leaf ?\) ?\) ?\{{ ?throw\b',
                      code, flags)
    python_set_again = re.search(r'\$Python ?=(?!=)', code[head.end():], flags)
    return bool(wiring and len(sets) == 2 and wiring.start() <= sets[0] and sets[1] < wiring.end()
                and check and wiring.end() <= check.start() < run.start() and not python_set_again)


def run_file(script: Path, tmp_path: Path, python: Path, web_exit: int = 0,
             *more: str) -> subprocess.CompletedProcess:
    environment = dict(os.environ, FAKE_WEB_EXIT=str(web_exit), **BACKSTOP)
    return subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script),
                           '-SkipBuild', '-Python', str(python), *more],
                          cwd=tmp_path, env=environment, capture_output=True, timeout=120)


def run_script(tmp_path: Path, python: Path, web_exit: int = 0, *more: str) -> subprocess.CompletedProcess:
    if not python_is_wired(SCRIPT.read_bytes().decode('utf-8-sig')):
        pytest.fail('start-workspace.ps1 does not run the -Python it is given: it would run the real .venv server')
    return run_file(SCRIPT, tmp_path, python, web_exit, *more)


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def test_the_script_is_ascii_or_utf8_with_a_bom_and_runs_the_web_command():
    data = SCRIPT.read_bytes()
    assert data.isascii() or data.startswith(b'\xef\xbb\xbf')
    text = data.decode('utf-8-sig')
    assert '-m research_desk web' in text
    assert 'exit $webExit' in text
    assert python_is_wired(text)


def test_the_backstop_refuses_to_start_a_server_whatever_the_env_file_says(env_file, monkeypatch, capsys):
    """Each value alone refuses (not an address to bind; not a login entry), and together they win
    over a .env that would start a server open to the outside with a real user."""
    assert not web_settings._bindable(BACKSTOP['WEB_HOST'])
    with pytest.raises(access.LoginEntryError):
        access.parse_users(BACKSTOP['WEB_AUTH_USERS'])
    entry = f'kim:{access.hash_password("correct horse battery")}'
    with pytest.raises(web_settings.WebSettingsError):
        web_settings.build(host=BACKSTOP['WEB_HOST'], auth_users=entry)
    with pytest.raises(web_settings.WebSettingsError):
        web_settings.build(host='127.0.0.1', auth_users=BACKSTOP['WEB_AUTH_USERS'])
    assert web_settings.build(host='0.0.0.0', auth_users=entry).login       # the .env alone would serve
    env_file.write_text(f'WEB_HOST=0.0.0.0\nWEB_AUTH_USERS={entry}\n', encoding='utf-8')
    for name, value in BACKSTOP.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(uvicorn, 'run', lambda *a, **k: pytest.fail('the backstop must never serve'))
    parser = argparse.ArgumentParser(prog='research_desk')
    register(parser.add_subparsers(dest='command', required=True))
    assert serve(parser.parse_args(['web'])) == 4
    out, err = capsys.readouterr()
    assert out == '' and err.startswith('웹 서버를 켜지 않았습니다. 이유: ')


def test_the_wiring_check_reads_code_not_comments():
    text = SCRIPT.read_bytes().decode('utf-8-sig')
    assert python_is_wired(text)
    commented = text.replace('[CmdletBinding()]', '# [CmdletBinding()]', 1)
    assert '[CmdletBinding()]' in commented and not python_is_wired(commented)
    assert not python_is_wired(text.replace('$pythonPath = $Python', '# $pythonPath = $Python', 1))
    assert not python_is_wired(text.replace(' -PathType Leaf', '', 1))


def doctored(text: str) -> dict[str, str]:
    """Copies of the script that keep every word the old substring check looked for but do not
    run the ``-Python`` they are given, or do not refuse an unknown parameter."""
    venv = "Join-Path $projectRoot '.venv\\Scripts\\python.exe'"
    copies = {
        'python-unused': re.sub(r'if \(\$Python\) \{.*?\n\}(?: else \{.*?\n\})?',
                                lambda _: f'$pythonPath = {venv}', text, count=1, flags=re.S),
        'another-python-run': text.replace('& $pythonPath -m research_desk web',
                                           f'& ({venv}) -m research_desk web', 1),
        'binding-in-a-comment': text.replace('[CmdletBinding()]', '# [CmdletBinding()]', 1),
    }
    for name, copy in copies.items():
        assert copy != text and '[CmdletBinding()]' in copy and '[string]$Python' in copy, name
    return copies


@needs_powershell
def test_a_copy_that_does_not_run_its_python_is_caught_and_its_run_agrees(tmp_path):
    """Each copy runs from a temporary folder (its own project root, no .venv there), so it can
    never reach this PC's interpreter. The check refuses every doctored copy; run, none of them
    runs the stand-in as the real one does (or, without [CmdletBinding()], takes -Port quietly)."""
    text = SCRIPT.read_bytes().decode('utf-8-sig')
    copies = {'as-is': text, **doctored(text)}
    for name, copy in copies.items():
        root = tmp_path / name
        (root / 'scripts').mkdir(parents=True)
        script = root / 'scripts' / 'start-workspace.ps1'
        script.write_bytes(copy.encode('ascii'))
        fake = fake_python(root)
        assert python_is_wired(copy) is (name == 'as-is'), name
        plain = run_file(script, root, fake, 0)
        printed = (plain.stdout + plain.stderr).decode('utf-8', errors='replace')
        runs_its_python = name in ('as-is', 'binding-in-a-comment')
        assert (plain.returncode, (root / 'args.txt').exists()) == (
            (0, True) if runs_its_python else (1, False)), (name, printed)
        (root / 'args.txt').unlink(missing_ok=True)
        unknown = run_file(script, root, fake, 0, '-Port', '9000')
        printed = (unknown.stdout + unknown.stderr).decode('utf-8', errors='replace')
        takes_it_quietly = name == 'binding-in-a-comment'                 # -Port slips into $args
        assert (unknown.returncode, (root / 'args.txt').exists()) == (
            (0, True) if takes_it_quietly else (1, False)), (name, printed)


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


@needs_powershell
def test_a_folder_is_not_a_python(tmp_path):
    folder = tmp_path / 'python.cmd'
    folder.mkdir()
    result = run_script(tmp_path, folder)
    printed = (result.stdout + result.stderr).decode('utf-8', errors='replace')
    assert result.returncode == 1
    assert 'Create the project .venv and install requirements-workspace.txt first.' in printed
