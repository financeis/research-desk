"""The web server image's HEALTHCHECK (Dockerfile), run here exactly as the image runs it.

Docker calls the container healthy while ``python -c <snippet>`` exits 0. The snippet must reach
the server on the container's own address whatever proxy the container's .env sets (a company
network's ``HTTP_PROXY`` without ``NO_PROXY``), and take a blank ``WEB_PORT`` for the default port
as the web command does. It stays a one-line exec-form ``CMD`` so the image runs it without a
shell. The tests run the snippet in this process (``exec``) against a small local server; no
Docker is needed.
"""
from __future__ import annotations

import http.server
import json
import re
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import research_desk

DOCKERFILE = Path(research_desk.__file__).resolve().parent.parent / 'Dockerfile'
DEAD_PROXY = 'http://127.0.0.1:1'   # nothing listens there: a request through it fails at once
PROXY_SETTINGS = ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy')
NO_PROXY_SETTINGS = ('NO_PROXY', 'no_proxy')
DEFAULT_PORT = '8520'


def healthcheck() -> tuple[str, list[str]]:
    """(options, exec-form CMD) of the Dockerfile's one HEALTHCHECK instruction."""
    text = DOCKERFILE.read_text(encoding='utf-8')
    joined = text.replace('\\\n', ' ')   # an instruction's continued lines
    found = re.findall(r'^HEALTHCHECK (?P<options>.*?)\s+CMD (?P<command>\[.*\])\s*$', joined, re.M)
    assert len(found) == 1, found
    options, command = found[0]
    return options, json.loads(command)


def snippet() -> str:
    options, command = healthcheck()
    assert command[:2] == ['python', '-c'] and len(command) == 3
    return command[2]


def run_snippet(code: str) -> int:
    """The exit code ``python -c code`` would give: 0/1 from ``sys.exit``, 1 for an uncaught error."""
    try:
        exec(compile(code, '<HEALTHCHECK>', 'exec'), {'__name__': '__main__'})
    except SystemExit as stop:
        return 0 if stop.code is None else stop.code
    except Exception:
        return 1
    return 0


@pytest.fixture
def no_proxy_settings(monkeypatch):
    """No proxy or port setting, and no opener kept by ``urlopen`` from an earlier call: each run of
    the snippet reads the settings afresh, as each health check (a new process) does."""
    for name in PROXY_SETTINGS + NO_PROXY_SETTINGS + ('WEB_PORT',):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(urllib.request, '_opener', None)
    return monkeypatch


@pytest.fixture
def health_server():
    """A local server answering ``GET /api/health`` with 200 (and 404 elsewhere)."""
    paths = []

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            ok = self.path == '/api/health'
            body = b'{"status": "ok"}' if ok else b'{}'
            self.send_response(200 if ok else 404)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(port=str(server.server_address[1]), paths=paths)
    server.shutdown()
    server.server_close()
    thread.join(5)


def test_the_healthcheck_is_one_exec_form_line():
    text = DOCKERFILE.read_text(encoding='utf-8')
    code = snippet()
    assert '\n' not in code
    assert re.search(r'^\s*CMD \["python", "-c", ".*"\]$', text, re.M)
    options, _ = healthcheck()
    assert '--timeout=5s' in options.split() and 'timeout=4' in code   # the snippet gives up first


def test_the_healthcheck_passes_on_a_healthy_server(no_proxy_settings, health_server):
    no_proxy_settings.setenv('WEB_PORT', health_server.port)
    assert run_snippet(snippet()) == 0
    assert health_server.paths == ['/api/health']


def test_the_healthcheck_ignores_a_proxy_set_for_the_container(no_proxy_settings, health_server):
    """A company network's .env sets HTTP_PROXY for Supabase, the bucket and the AI: the check of
    the container's own address must not go through it."""
    no_proxy_settings.setenv('WEB_PORT', health_server.port)
    for name in PROXY_SETTINGS:
        no_proxy_settings.setenv(name, DEAD_PROXY)
    assert urllib.request.getproxies().get('http') == DEAD_PROXY   # Python would use it by default
    assert run_snippet(snippet()) == 0
    assert health_server.paths == ['/api/health']


def test_the_healthcheck_fails_when_the_server_does_not_answer(no_proxy_settings, health_server):
    no_proxy_settings.setenv('WEB_PORT', health_server.port)
    code = snippet().replace('/api/health', '/api/not-health')
    assert run_snippet(code) == 1


@pytest.mark.parametrize('port', [None, '', '   ', '\t'])
def test_a_blank_web_port_means_the_default_port(no_proxy_settings, port):
    """Like the web command (WEB_PORT blank = 8520). The request is caught before it leaves."""
    if port is not None:
        no_proxy_settings.setenv('WEB_PORT', port)
    asked = []

    def fake_open(self, fullurl, data=None, timeout=None):
        asked.append(fullurl if isinstance(fullurl, str) else fullurl.full_url)
        return SimpleNamespace(status=200)

    no_proxy_settings.setattr(urllib.request.OpenerDirector, 'open', fake_open)
    assert run_snippet(snippet()) == 0
    assert asked == [f'http://127.0.0.1:{DEFAULT_PORT}/api/health']
