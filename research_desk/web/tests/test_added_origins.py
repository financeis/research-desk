"""web.app: origins added with ``create_app(added_origins=…)`` (WEB_ALLOWED_ORIGINS).

An added origin is compared scheme, host and port (``access.origin_key``: case and the default
port do not matter): with only ``https://desk.example.com`` added, a write from
``https://desk.example.com`` or ``https://desk.example.com:443`` goes through, and one from
``http://desk.example.com`` (the same host over plain HTTP), another port or another host is the
old 403. The app's own pages may write over http or https (as the old ``host:port`` comparison
let them), so they still go through
whatever their scheme; reads are never refused; without added origins the app is the old one.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from research_desk.web import access
from research_desk.web.app import create_app

from .fakes import FORBIDDEN, UNDO_UNKNOWN

UNDO = '/api/review/undo/unknown'
DESK = access.origin_key('https://desk.example.com')


@pytest.fixture
def desk_app(dist):
    return create_app(dist=dist, added_origins={DESK})


def write_from(app, origin: str):
    with TestClient(app) as client:
        return client.post(UNDO, headers={'origin': origin})


@pytest.mark.parametrize('origin', ['https://desk.example.com', 'https://desk.example.com:443',
                                    'HTTPS://DESK.EXAMPLE.COM', 'http://127.0.0.1:8520',
                                    'https://127.0.0.1:8520', 'http://localhost:5173'])
def test_an_added_origin_and_the_own_pages_may_write(desk_app, origin):
    response = write_from(desk_app, origin)
    assert (response.status_code, response.json()) == (409, UNDO_UNKNOWN)


@pytest.mark.parametrize('origin', ['http://desk.example.com', 'http://desk.example.com:443',
                                    'https://desk.example.com:8443', 'https://evil.desk.example.com',
                                    'https://desk.example.com.evil.com', 'https://example.com', 'null',
                                    'desk.example.com', 'https://desk.example.com/app'])
def test_anything_else_may_not(desk_app, origin):
    response = write_from(desk_app, origin)
    assert (response.status_code, response.json()) == (403, FORBIDDEN)


def test_an_added_origin_with_its_own_port_and_plain_http(dist):
    app = create_app(dist=dist, added_origins={access.origin_key('http://desk.example.com:8080')})
    assert write_from(app, 'http://desk.example.com:8080').status_code == 409
    assert write_from(app, 'http://desk.example.com').status_code == 403
    assert write_from(app, 'https://desk.example.com:8080').status_code == 403


def test_an_origin_added_with_its_default_port_matches_one_sent_without_it(dist):
    app = create_app(dist=dist, added_origins={access.origin_key('https://desk.example.com:443')})
    assert write_from(app, 'https://desk.example.com').status_code == 409


def test_reads_from_anywhere_are_not_refused(desk_app):
    with TestClient(desk_app) as client:
        for origin in ('http://desk.example.com', 'https://example.com'):
            assert client.get('/api/health', headers={'origin': origin}).status_code == 200


def test_without_added_origins_the_app_refuses_them_as_before(app):
    assert write_from(app, 'https://desk.example.com').status_code == 403
