"""web.access: the login entries of WEB_AUTH_USERS and the Basic header (standard library only).

- the hash text is ``scrypt.16384.8.1.<32 hex>.<64 hex>``, ``$``-free, with a fresh salt each time;
  the right password verifies and a wrong one does not;
- ``parse_users``: unset, empty or blank is no users; every item is checked and the first bad one
  (empty, not ``이름:해시``, a bad name, a plain text password, a bad hash, other parameters, a name
  given twice) is refused with its position, never its hash;
- ``basic_credentials``: the scheme in any case, UTF-8, the first colon splits; anything else None,
  and so is a header over 4096 bytes (before it is decoded) or a password over 1024 UTF-8 bytes.
"""
from __future__ import annotations

import base64
import re

import pytest

from research_desk.web import access

PASSWORD = 'correct horse battery'
SALT = bytes(range(16))


@pytest.fixture(scope='module')
def stored_text() -> str:
    return access.hash_password(PASSWORD, salt=SALT)


def test_the_hash_text_has_fixed_parameters_and_no_dollar_sign(stored_text):
    assert re.fullmatch(r'scrypt\.16384\.8\.1\.[0-9a-f]{32}\.[0-9a-f]{64}', stored_text)
    assert '$' not in stored_text
    assert stored_text.split('.')[4] == SALT.hex()
    assert (access.SCRYPT_N, access.SCRYPT_R, access.SCRYPT_P, access.KEY_BYTES) == (16384, 8, 1, 32)


def test_each_hash_has_its_own_salt():
    first, second = access.hash_password(PASSWORD), access.hash_password(PASSWORD)
    assert first != second
    assert access.verify(PASSWORD, access.parse_hash(first))
    assert access.verify(PASSWORD, access.parse_hash(second))


def test_the_right_password_verifies_and_others_do_not(stored_text):
    stored = access.parse_hash(stored_text)
    assert stored == access.PasswordHash(salt=SALT, key=bytes.fromhex(stored_text.split('.')[5]))
    assert access.verify(PASSWORD, stored) is True
    for wrong in ('correct horse batterY', 'correct horse battery ', '', PASSWORD[:-1]):
        assert access.verify(wrong, stored) is False


def test_a_korean_password_round_trips():
    stored = access.parse_hash(access.hash_password('한글 비밀번호도 됩니다'))
    assert access.verify('한글 비밀번호도 됩니다', stored)
    assert not access.verify('한글 비밀번호도 됩니다.', stored)


def test_a_dummy_hash_matches_no_password():
    dummy = access.dummy_hash()
    assert (len(dummy.salt), len(dummy.key)) == (16, 32)
    assert access.dummy_hash() != dummy
    assert not access.verify(PASSWORD, dummy)


@pytest.mark.parametrize('name', ['kim', 'a', 'A.b_c-9', 'x' * 32])
def test_good_names(name):
    assert access.valid_name(name)


@pytest.mark.parametrize('name', ['', 'x' * 33, 'kim lee', 'kim:lee', 'kim,lee', '김', 'kim$', 'kim\n'])
def test_bad_names(name):
    assert not access.valid_name(name)


# ── WEB_AUTH_USERS ──────────────────────────────────────────────────────────

@pytest.mark.parametrize('raw', [None, '', '   ', '\t'])
def test_no_users(raw):
    assert access.parse_users(raw) == {}


def test_users_are_read_in_order(stored_text):
    other = access.hash_password('another long password')
    users = access.parse_users(f' kim:{stored_text} , lee.s-1:{other}')
    assert list(users) == ['kim', 'lee.s-1']
    assert users['kim'] == access.parse_hash(stored_text)
    assert access.verify('another long password', users['lee.s-1'])


def bad(raw: str) -> str:
    with pytest.raises(access.LoginEntryError) as excinfo:
        access.parse_users(raw)
    return str(excinfo.value)


def test_every_bad_item_is_refused_with_its_position_and_never_its_hash(stored_text):
    def parameters(prefix: str) -> str:
        return stored_text.replace('scrypt.16384.8.1.', prefix, 1)

    weak = parameters('scrypt.1024.8.1.')
    cases = {
        f'kim:{stored_text},': 'WEB_AUTH_USERS의 2번째 항목이 비어 있습니다',
        f'kim:{stored_text},,lee:{stored_text}': 'WEB_AUTH_USERS의 2번째 항목이 비어 있습니다',
        'kim': "WEB_AUTH_USERS의 1번째 항목이 '이름:해시' 모양이 아닙니다",
        f'kim:{stored_text}:x': "WEB_AUTH_USERS의 1번째 항목이 '이름:해시' 모양이 아닙니다",
        f'김:{stored_text}': 'WEB_AUTH_USERS의 1번째 항목의 이름은 영문·숫자·.·_·- 1~32자여야 합니다',
        f':{stored_text}': 'WEB_AUTH_USERS의 1번째 항목의 이름은',
        'kim:my-plain-password-1': 'WEB_AUTH_USERS의 1번째 항목의 해시가 web --hash-password로 만든 모양',
        f'kim:{stored_text.upper()}': '해시가 web --hash-password로 만든 모양',
        f'kim:{stored_text[:-2]}': '해시가 web --hash-password로 만든 모양',
        f'kim:{stored_text.replace("scrypt.", "scrypt$")}': '해시가 web --hash-password로 만든 모양',
        f'kim:{weak}': 'WEB_AUTH_USERS의 1번째 항목의 해시의 매개변수가 정해진 값(scrypt.16384.8.1)과 다릅니다',
        f'kim:{parameters("scrypt.16384.1.1.")}': '해시의 매개변수가 정해진 값',
        f'kim:{parameters("scrypt.16384.8.2.")}': '해시의 매개변수가 정해진 값',
        f'kim:{parameters("scrypt.016384.8.1.")}': '해시의 매개변수가 정해진 값',
        f'kim:{stored_text},lee:{stored_text},kim:{stored_text}':
            'WEB_AUTH_USERS의 3번째 항목의 이름이 1번째 항목과 같습니다',
    }
    for raw, expected in cases.items():
        reason = bad(raw)
        assert expected in reason, raw
        assert stored_text.split('.')[5] not in reason and 'plain-password' not in reason
        assert '\n' not in reason


# ── the Basic header ─────────────────────────────────────────────────────────

def basic(text: str, scheme: str = 'Basic') -> str:
    return f'{scheme} {base64.b64encode(text.encode("utf-8")).decode("ascii")}'


@pytest.mark.parametrize('header,expected', [
    (basic('kim:pw'), ('kim', 'pw')),
    (basic('kim:pw', 'basic'), ('kim', 'pw')),
    (basic('kim:pw', 'BASIC'), ('kim', 'pw')),
    (basic('kim:p:w'), ('kim', 'p:w')),      # only the first colon splits
    (basic('kim:'), ('kim', '')),
    (basic('김:비밀번호'), ('김', '비밀번호')),
    ('  ' + basic('kim:pw') + '  ', ('kim', 'pw')),
])
def test_basic_credentials(header, expected):
    assert access.basic_credentials(header) == expected


@pytest.mark.parametrize('header', [
    '', 'Basic', 'Basic ', 'Bearer abc', basic('kim:pw', 'Digest'), 'Basic !!!!', 'Basic a2lt',
    basic('kim-without-colon'), 'Basic ' + base64.b64encode(b'kim:\xff\xfe').decode('ascii'),
])
def test_anything_else_is_not_credentials(header):
    assert access.basic_credentials(header) is None


def test_the_bounds():
    assert (access.MAX_AUTHORIZATION_BYTES, access.MAX_PASSWORD_BYTES) == (4096, 1024)


@pytest.mark.parametrize('password', ['p' * 1024, '가' * 341, 'p' * 1021 + '가'],
                         ids=['1024 ascii', '341 hangul', '1021 ascii + hangul'])
def test_a_password_of_up_to_1024_utf8_bytes_is_read(password):
    assert access.basic_credentials(basic(f'kim:{password}')) == ('kim', password)


@pytest.mark.parametrize('password', ['p' * 1025, '가' * 342, 'p' * 1022 + '가'],
                         ids=['1025 ascii', '342 hangul', '1022 ascii + hangul'])
def test_a_password_over_1024_utf8_bytes_is_not_credentials(password):
    assert access.basic_credentials(basic(f'kim:{password}')) is None


def test_a_header_over_4096_bytes_is_refused_before_it_is_decoded(monkeypatch):
    fits = basic('n' * 2900 + ':pw')
    assert len(fits) <= 4096 and access.basic_credentials(fits) == ('n' * 2900, 'pw')
    too_long = basic('n' * 3100 + ':pw')
    assert len(too_long) > 4096

    def no_decoding(*args, **kwargs):
        raise AssertionError('a header over the bound must not be decoded')

    monkeypatch.setattr(access.base64, 'b64decode', no_decoding)
    assert access.basic_credentials(too_long) is None
    assert access.basic_credentials('Basic ' + 'A' * 5000) is None
    assert access.basic_credentials(' ' * 4097) is None


# ── origins ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('text,key', [
    ('https://desk.example.com', ('https', 'desk.example.com', 443)),
    ('https://desk.example.com:443', ('https', 'desk.example.com', 443)),   # the default port
    ('https://desk.example.com/', ('https', 'desk.example.com', 443)),
    ('HTTPS://Desk.Example.COM', ('https', 'desk.example.com', 443)),
    ('https://desk.example.com:8443', ('https', 'desk.example.com', 8443)),
    ('http://desk.example.com', ('http', 'desk.example.com', 80)),
    ('http://desk.example.com:80', ('http', 'desk.example.com', 80)),
    ('http://127.0.0.1:8520', ('http', '127.0.0.1', 8520)),
    ('https://[::1]:8443', ('https', '::1', 8443)),
    (' https://desk.example.com ', ('https', 'desk.example.com', 443)),
])
def test_origin_keys(text, key):
    assert access.origin_key(text) == key


@pytest.mark.parametrize('text', [
    'null', '', 'desk.example.com', 'desk.example.com:443', '//desk.example.com', 'ftp://desk.example.com',
    'https://', 'https://desk.example.com/app', 'https://desk.example.com?x=1', 'https://desk.example.com#a',
    'https://kim@desk.example.com', 'https://kim:pw@desk.example.com', 'https://desk.example.com:99999',
    'https://desk.example.com:port', 'https://*.example.com', '*',
])
def test_anything_else_is_not_an_origin(text):
    assert access.origin_key(text) is None


@pytest.mark.parametrize('text,key', [
    ('http://desk.example.com:1', ('http', 'desk.example.com', 1)),
    ('https://desk.example.com:65535', ('https', 'desk.example.com', 65535)),
    ('https://desk_1.example.com', ('https', 'desk_1.example.com', 443)),
    ('http://10.0.0.5:8080', ('http', '10.0.0.5', 8080)),
    ('https://[fe80::1]:8443', ('https', 'fe80::1', 8443)),
])
def test_the_edges_of_an_origin_still_read(text, key):
    assert access.origin_key(text) == key


@pytest.mark.parametrize('text', [
    'https://desk.example.com:0', 'http://127.0.0.1:0', 'https://desk example.com', 'https://desk.example.com:',
    'http://[::1]:', 'https://desk.example.com?', 'https://desk.example.com/?', 'https://desk.example.com#',
    'https://desk.example.com/#', 'https://desk.example.com.', 'https://[::1%25lo0]:443', 'https://[::1%lo0]',
    'https://[fe80::1%25eth0]', 'https://dësk.example.com', 'https://desk\t.example.com',
    'https://-desk.example.com', 'https://desk%2eexample.com', 'https://[desk]',
], ids=['port 0', 'port 0 ip', 'space', 'trailing colon', 'trailing colon ipv6', 'query mark', 'slash query mark',
        'hash', 'slash hash', 'trailing dot', 'zone encoded', 'zone', 'zone link-local', 'not ascii', 'tab inside', 'leading dash', 'percent', 'bracketed name'])
def test_a_malformed_origin_is_not_an_origin(text):
    """Port 1–65535, nothing after the port, the host as the allowed-host rule has it (no
    space, no trailing dot, no IPv6 zone)."""
    assert access.origin_key(text) is None


@pytest.mark.parametrize('host,valid', [
    ('desk.example.com', True), ('10.0.0.5', True), ('[::1]', True), ('[fe80::1]', True), ('desk_1', True),
    ('[::1%eth0]', False), ('[::1%25eth0]', False), ('desk.example.com.', False), ('desk example.com', False),
    ('Desk.example.com', False), ('::1', False), ('[desk]', False), ('', False), ('*.example.com', False),
])
def test_valid_host(host, valid):
    """The one host rule of ``WEB_ALLOWED_HOSTS`` and of an origin's host (lower case)."""
    assert access.valid_host(host) is valid
