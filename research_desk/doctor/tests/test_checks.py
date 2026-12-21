"""doctor's checks: every check's 정상 / 문제 / 건너뜀, both profiles, the exit code, no secret value
in any output, and nothing written. Every way out is a fake (see conftest.py)."""
from __future__ import annotations

import base64
import builtins
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from research_desk.core import db, pdfstore
from research_desk.core.tests.fake_s3 import client_error
from research_desk.doctor import checks, report
from research_desk.doctor.checks import OK, OPTIONAL, PROBLEM, REQUIRED, SKIPPED
from research_desk.doctor.tests.conftest import (
    DB_URL,
    LOGIN_HASH,
    SERVICE_KEY,
    assert_no_secrets,
    remote_on,
)

# The real functions, kept before conftest's clean_env swaps them for refusing fakes.
REAL_CHECK_BUCKET = pdfstore.check_bucket
REAL_RUN_GIT = checks._run_git

FULL_ONLY = {'db_direct', 'telegram', 'kis', 'codex', 'git_hooks'}


def run(profile: str = 'full') -> checks.Report:
    return checks.run_checks(profile)


def by_key(result: checks.Report) -> dict[str, checks.Result]:
    return {r.key: r for r in result.results}


def one(key: str, profile: str = 'full') -> checks.Result:
    return by_key(run(profile))[key]


def outputs(result: checks.Report) -> str:
    return report.as_table(result) + '\n' + report.as_json(result)


# ── the whole run ────────────────────────────────────────────────────────────

def test_a_healthy_pc_passes_every_check_of_the_full_profile(healthy):
    result = run('full')
    assert [r.key for r in result.results] == [c.key for c in checks.CHECKS]
    assert {r.key: r.status for r in result.results} == {c.key: OK for c in checks.CHECKS}
    assert result.ready and result.exit_code == 0
    assert healthy.rest.calls == [(('https://ref.supabase.co', SERVICE_KEY), {})]
    assert healthy.catalog.calls == [((DB_URL,), {})]
    assert_no_secrets(outputs(result))


def test_the_web_profile_skips_what_a_web_server_does_not_need(healthy, monkeypatch):
    monkeypatch.delenv('SUPABASE_DB_URL')
    for name in ('TELEGRAM_API_ID', 'KIS_APP_KEY'):
        monkeypatch.delenv(name)
    result = run('web')
    statuses = {r.key: (r.need, r.status) for r in result.results}
    for key in FULL_ONLY:
        assert statuses[key] == (checks.OFF, SKIPPED)
        assert by_key(result)[key].detail == 'web 프로필에서는 보지 않습니다'
    assert {key for key, (need, status) in statuses.items() if need == REQUIRED} == {
        'settings', 'db_rest', 'stock_list', 'pdf_store', 'frontend', 'web_start', 'favorites'}
    assert statuses['ai_keys'] == (OPTIONAL, OK)
    assert result.exit_code == 0
    assert healthy.catalog.calls == [] and healthy.git.calls == []


@pytest.mark.parametrize('profile', ['full', 'web'])
def test_required_and_optional_follow_the_profile_table(profile):
    expected = {
        'full': {'settings': REQUIRED, 'db_rest': REQUIRED, 'db_direct': REQUIRED, 'stock_list': REQUIRED,
                 'pdf_store': REQUIRED, 'frontend': REQUIRED, 'web_start': REQUIRED, 'favorites': REQUIRED,
                 'ai_keys': OPTIONAL, 'telegram': OPTIONAL, 'kis': OPTIONAL, 'codex': OPTIONAL,
                 'git_hooks': OPTIONAL},
        'web': {'settings': REQUIRED, 'db_rest': REQUIRED, 'db_direct': checks.OFF, 'stock_list': REQUIRED,
                'pdf_store': REQUIRED, 'frontend': REQUIRED, 'web_start': REQUIRED, 'favorites': REQUIRED,
                'ai_keys': OPTIONAL, 'telegram': checks.OFF, 'kis': checks.OFF, 'codex': checks.OFF,
                'git_hooks': checks.OFF},
    }[profile]
    assert {c.key: c.needs[profile] for c in checks.CHECKS} == expected


def test_an_empty_pc_is_not_ready_and_says_what_to_fix(clean_env):
    result = run('full')
    statuses = {r.key: r.status for r in result.results}
    assert statuses['settings'] == PROBLEM
    assert statuses['db_rest'] == SKIPPED and statuses['db_direct'] == SKIPPED
    assert result.exit_code == 4
    assert {r.key for r in result.not_ready} == {'settings', 'db_rest', 'db_direct', 'stock_list',
                                                  'pdf_store', 'frontend'}
    for r in result.results:
        assert r.detail and '\n' not in r.detail


def test_optional_problems_do_not_change_the_exit_code(healthy, monkeypatch):
    for name in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'TELEGRAM_API_HASH', 'KIS_APP_SECRET'):
        monkeypatch.delenv(name)
    healthy.which.pop('codex')
    healthy.git.answer = subprocess.CompletedProcess(['git'], 1, stdout='', stderr='')
    result = run('full')
    assert {r.key for r in result.results if r.status == PROBLEM} == {'ai_keys', 'telegram', 'kis',
                                                                       'codex', 'git_hooks'}
    assert result.exit_code == 0


def test_a_required_check_that_was_skipped_is_not_ready(healthy, monkeypatch):
    monkeypatch.delenv('SUPABASE_DB_URL')
    result = run('full')
    assert by_key(result)['db_direct'].status == SKIPPED
    assert result.exit_code == 4


def test_a_check_that_fails_unexpectedly_is_its_own_problem_and_the_rest_still_run(healthy):
    healthy.rest.answer = RuntimeError(f'boom with {SERVICE_KEY} at {DB_URL}')
    result = run('full')
    rest = by_key(result)['db_rest']
    assert rest.status == PROBLEM
    assert rest.detail == '점검 중 예상하지 못한 오류가 났습니다(RuntimeError)'
    assert all(r.status == OK for r in result.results if r.key != 'db_rest')
    assert result.exit_code == 4
    assert_no_secrets(outputs(result))


def test_an_unknown_profile_is_refused():
    with pytest.raises(ValueError):
        checks.run_checks('everything')


# ── settings and .env ────────────────────────────────────────────────────────

@pytest.mark.parametrize('profile,missing,named', [
    ('full', 'SUPABASE_URL', 'SUPABASE_URL'),
    ('full', 'SUPABASE_SERVICE_KEY', 'SUPABASE_SERVICE_KEY'),
    ('full', 'SUPABASE_DB_URL', 'SUPABASE_DB_URL'),
    ('web', 'SUPABASE_SERVICE_KEY', 'SUPABASE_SERVICE_KEY'),
])
def test_a_missing_db_setting_is_named(healthy, monkeypatch, profile, missing, named):
    monkeypatch.setenv(missing, '  ')   # blank counts as missing
    result = one('settings', profile)
    assert result.status == PROBLEM
    assert result.detail.startswith(f'{named} 값이 없습니다.')


def test_the_web_profile_does_not_need_the_direct_db_address(healthy, monkeypatch):
    monkeypatch.delenv('SUPABASE_DB_URL')
    result = one('settings', 'web')
    assert result.status == OK
    assert result.detail == 'SUPABASE_URL, SUPABASE_SERVICE_KEY 있음(환경 변수(.env 파일 없음)에서 읽음)'


def test_settings_come_from_a_env_file_or_the_environment_alone(clean_env, env_file, monkeypatch):
    env_file.write_text(f'SUPABASE_URL=https://ref.supabase.co\nSUPABASE_SERVICE_KEY={SERVICE_KEY}\n'
                        f'SUPABASE_DB_URL={DB_URL}\n', encoding='utf-8')
    monkeypatch.setenv('SUPABASE_URL', 'https://from-the-environment.supabase.co')
    clean_env.rest.answer = 200
    clean_env.catalog.answer = (frozenset(checks.names.TABLES), frozenset(checks.names.FUNCTIONS))
    result = run('full')
    assert result.env_file
    assert by_key(result)['settings'].detail.endswith('(.env 파일과 환경 변수에서 읽음)')
    # a variable already set wins over the .env line
    assert clean_env.rest.calls == [(('https://from-the-environment.supabase.co', SERVICE_KEY), {})]
    assert_no_secrets(outputs(result))


# ── the DB ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('status,start', [
    (401, 'Supabase가 키를 거부했습니다(HTTP 401).'),
    (403, 'Supabase가 키를 거부했습니다(HTTP 403).'),
    (404, 'Supabase REST가 예상과 다르게 답했습니다(HTTP 404).'),
    (500, 'Supabase REST가 예상과 다르게 답했습니다(HTTP 500).'),
])
def test_the_rest_check_reads_the_answer(healthy, status, start):
    healthy.rest.answer = status
    result = one('db_rest')
    assert result.status == PROBLEM and result.detail.startswith(start)


def test_the_rest_check_without_an_answer(healthy):
    healthy.rest.answer = db.DBUnreachable('ConnectTimeout')
    result = one('db_rest')
    assert result.status == PROBLEM
    assert result.detail.startswith('Supabase REST에 닿지 못했습니다(ConnectTimeout).')
    assert 'scripts/check-network.ps1' in result.detail


def _jwt_part(data) -> str:
    raw = data if isinstance(data, bytes) else json.dumps(data).encode('utf-8')
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def fake_jwt(payload) -> str:
    """A key shaped like Supabase's old JWT keys, made here (never a real one): a fake signature."""
    return '.'.join((_jwt_part({'alg': 'HS256', 'typ': 'JWT'}), _jwt_part(payload),
                     _jwt_part(b'fake-signature-SECRET-0011')))


def _claims(role=None) -> dict:
    claims = {'iss': 'supabase', 'ref': 'fakeprojectref0012', 'iat': 1700000000, 'exp': 2000000000}
    return claims if role is None else {**claims, 'role': role}


def assert_no_key_material(text: str, key: str) -> None:
    """Neither the key, nor a part of it, nor what its payload says (the role read from it included)."""
    assert key not in text
    for piece in key.split('.'):
        assert piece not in text
    for word in ('fakeprojectref0012', '1700000000', '2000000000', 'anon', 'authenticated', 'FAKE-00',
                 'sb_publishable_', 'sb_secret_'):
        assert word not in text


@pytest.mark.parametrize('key', [fake_jwt(_claims('anon')), fake_jwt(_claims('authenticated')),
                                 fake_jwt(_claims('')), 'sb_publishable_FAKE-0013'],
                         ids=['anon', 'authenticated', 'empty role', 'publishable'])
def test_another_kind_of_key_in_the_service_key_setting_is_a_problem(healthy, monkeypatch, key):
    """Read on this PC from the key itself (no network, no signature check): the key is not sent."""
    monkeypatch.setenv('SUPABASE_SERVICE_KEY', key)
    result = run('web')
    rest = by_key(result)['db_rest']
    assert rest.status == PROBLEM
    assert rest.detail.startswith('서비스 키 자리에 다른 종류의 키가 들어 있습니다.')
    assert 'SUPABASE_SERVICE_KEY' in rest.detail
    assert healthy.rest.calls == []
    assert result.exit_code == 4
    assert_no_key_material(outputs(result), key)


def test_a_service_role_key_is_called_the_service_key_when_rest_answers(healthy, monkeypatch):
    key = fake_jwt(_claims('service_role'))
    monkeypatch.setenv('SUPABASE_SERVICE_KEY', key)
    result = run('full')
    assert by_key(result)['db_rest'] == checks.Result('db_rest', 'DB 연결(REST)', REQUIRED, OK,
                                                      'Supabase REST가 서비스 키로 답했습니다')
    assert healthy.rest.calls == [(('https://ref.supabase.co', key), {})]
    assert_no_key_material(outputs(result), key)


@pytest.mark.parametrize('key', ['sb_secret_FAKE-0014', SERVICE_KEY, fake_jwt(_claims()),
                                 f'{_jwt_part({"alg": "HS256"})}.not-json-0015.{_jwt_part(b"sig")}',
                                 f'{_jwt_part({"alg": "HS256"})}.{_jwt_part([1, 2])}.{_jwt_part(b"sig")}',
                                 'one-SECRET-16.two-SECRET-17.three-SECRET-18.four-SECRET-19',
                                 'first-SECRET-20.second-SECRET-21'],
                         ids=['secret', 'plain', 'no role', 'payload not json', 'payload not an object',
                              'four parts', 'two parts'])
def test_a_key_whose_kind_cannot_be_read_is_not_called_the_service_key(healthy, monkeypatch, key):
    monkeypatch.setenv('SUPABASE_SERVICE_KEY', key)
    result = run('full')
    rest = by_key(result)['db_rest']
    assert rest.status == OK and rest.detail == 'Supabase REST가 답했습니다'
    assert healthy.rest.calls == [(('https://ref.supabase.co', key), {})]
    assert_no_key_material(outputs(result), key)


def test_an_address_the_key_is_not_sent_to_is_named_not_shown(healthy, monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://ref.supabase.co')
    healthy.rest.answer = db.DBUnreachable(db.REST_NOT_HTTPS)
    result = one('db_rest')
    assert result.status == PROBLEM
    assert result.detail.startswith(f'Supabase REST에 닿지 못했습니다({db.REST_NOT_HTTPS}).')
    assert 'ref.supabase.co' not in result.detail


def test_the_rest_check_waits_for_the_settings(healthy, monkeypatch):
    monkeypatch.delenv('SUPABASE_SERVICE_KEY')
    result = one('db_rest')
    assert result.status == SKIPPED and '설정 값' in result.detail
    assert healthy.rest.calls == []


def test_the_direct_check_names_what_the_migrations_have_not_made(healthy):
    healthy.catalog.answer = (frozenset(checks.names.TABLES) - {'stock_price_daily', 'peer_builds'},
                              frozenset(checks.names.FUNCTIONS) - {'rank_investor_flows'})
    result = one('db_direct')
    assert result.status == PROBLEM
    assert result.detail == ('연결은 되지만 없는 것이 있습니다: 표 stock_price_daily, peer_builds / '
                             'DB 함수 rank_investor_flows. migrations/의 SQL을 번호 순서대로 적용하세요')


def test_the_direct_check_without_a_connection(healthy):
    healthy.catalog.answer = db.DBUnreachable('InvalidPasswordError')
    result = one('db_direct')
    assert result.status == PROBLEM
    assert result.detail.startswith('DB에 직접 연결하지 못했습니다(InvalidPasswordError).')


def test_the_direct_check_waits_for_its_setting(healthy, monkeypatch):
    monkeypatch.delenv('SUPABASE_DB_URL')
    assert one('db_direct').status == SKIPPED
    assert healthy.catalog.calls == []


def test_the_direct_check_passes_when_every_name_is_there(healthy):
    result = one('db_direct')
    assert result.status == OK
    assert result.detail == '연결됨. 필요한 표 15개와 DB 함수 4개가 모두 있습니다'


# ── the stock list ───────────────────────────────────────────────────────────

def test_the_stock_list_matches_its_version(healthy):
    assert one('stock_list').detail == 'KRX@2026-10-09, 2종목. 버전 정보와 내용이 맞습니다'


def test_a_missing_stock_list(healthy, monkeypatch, tmp_path):
    monkeypatch.setenv('KRX_CSV_PATH', str(tmp_path / 'nowhere.csv'))
    result = one('stock_list')
    assert result.status == PROBLEM and result.detail.startswith('종목표를 읽지 못했습니다: 파일이 없습니다')


@pytest.mark.parametrize('damage,reason', [
    ('delete', '종목표 옆에 버전 정보 파일이 없습니다'),
    ('garble', '버전 정보 파일을 읽을 수 없습니다'),
    ('change', '종목표 내용이 버전 정보(KRX@2026-10-09)와 다릅니다'),
])
def test_a_stock_list_that_does_not_match_its_version(healthy, damage, reason):
    path = Path(os.environ['KRX_CSV_PATH'])
    version = path.with_name(path.stem + '.version.json')
    assert version.is_file()
    if damage == 'delete':
        version.unlink()
    elif damage == 'garble':
        version.write_text('{not json', encoding='utf-8')
    else:
        with path.open('ab') as handle:
            handle.write('000660,SK하이닉스,KOSPI,반도체,메모리반도체,DRAM\n'.encode('utf-8'))
    result = one('stock_list')
    assert result.status == PROBLEM
    assert result.detail.startswith(reason + '. ')
    assert 'stocks set-version --as-of <자료 기준일>' in result.detail


# ── the PDF store ────────────────────────────────────────────────────────────

def test_the_storage_folder_must_exist(healthy, monkeypatch, tmp_path):
    monkeypatch.setenv('STORAGE_BASE_DIR', str(tmp_path / 'missing'))
    result = one('pdf_store')
    assert result.status == PROBLEM and 'STORAGE_BASE_DIR' in result.detail and '없습니다' in result.detail
    assert not (tmp_path / 'missing').exists()


def test_the_storage_folder_must_be_a_folder(healthy, monkeypatch, tmp_path):
    (tmp_path / 'a-file').write_text('x', encoding='utf-8')
    monkeypatch.setenv('STORAGE_BASE_DIR', str(tmp_path / 'a-file'))
    result = one('pdf_store')
    assert result.status == PROBLEM and '폴더가 아니라 파일입니다' in result.detail


def test_with_the_remote_off_only_the_folder_is_looked_at(healthy):
    result = one('pdf_store')
    assert result.status == OK and '원격 보관소는 꺼져 있습니다' in result.detail
    assert healthy.bucket.calls == []


def test_with_the_remote_on_the_bucket_must_answer(healthy, monkeypatch):
    remote_on(monkeypatch)
    healthy.bucket.answer = 'answered'
    result = one('pdf_store')
    assert result.status == OK and result.detail.endswith('원격 보관소 버킷이 답했습니다')
    assert healthy.bucket.calls == [((), {})]


def test_a_wrong_remote_setting_is_named_not_shown(healthy, monkeypatch):
    remote_on(monkeypatch)
    monkeypatch.setenv('STORAGE_S3_ENDPOINT', 'ftp://somewhere')
    result = one('pdf_store')
    assert result.status == PROBLEM and result.detail.startswith('PDF 보관소 설정 오류: STORAGE_S3_ENDPOINT')
    assert healthy.bucket.calls == []
    assert_no_secrets(result.detail)


@pytest.mark.parametrize('code,status', [('AccessDenied', 403), ('NoSuchBucket', 404)])
def test_the_real_probe_reports_a_refusal_without_secrets(healthy, monkeypatch, code, status):
    """pdfstore.check_bucket itself, on a client that answers head_bucket with an error."""
    remote_on(monkeypatch)

    class Client:
        calls = []

        def head_bucket(self, **kwargs):
            self.calls.append(kwargs)
            raise client_error(code, status, 'HeadBucket')

    built = []
    monkeypatch.setattr(pdfstore, '_build_client', lambda remote, purpose: built.append(purpose) or Client())
    monkeypatch.setattr(pdfstore, 'check_bucket', REAL_CHECK_BUCKET)
    result = one('pdf_store')
    assert result.status == PROBLEM
    assert result.detail.startswith(f'PDF 보관소 요청이 실패했습니다: head_bucket (ClientError {code} HTTP {status})')
    assert built == [pdfstore.PROBE] and Client.calls == [{'Bucket': 'research-pdfs'}]
    assert_no_secrets(result.detail)



# ── the screen build and the web start rule ──────────────────────────────────

def test_the_screen_build_must_be_there(healthy):
    checks.FRONTEND_INDEX.unlink()
    result = one('frontend')
    assert result.status == PROBLEM and 'npm run build' in result.detail


def test_the_screen_build_needs_its_assets_folder_too(healthy):
    """index.html alone (a build stopped halfway, a copied file): the web command stops as it starts."""
    assert one('frontend').detail == 'frontend/dist/index.html과 frontend/dist/assets 폴더 있음'
    assets = checks.FRONTEND_INDEX.parent / 'assets'
    assets.rmdir()
    result = one('frontend')
    assert result.status == PROBLEM
    assert 'frontend/dist/assets' in result.detail and 'npm run build' in result.detail
    assets.write_text('not a folder', encoding='utf-8')
    assert one('frontend').status == PROBLEM


def test_the_web_starts_on_this_pc_by_default(healthy):
    result = one('web_start')
    assert result.status == OK
    assert result.detail == 'web 명령이 127.0.0.1:8520에서 켜집니다(로그인 없음, 이 PC에서만 열림)'


def test_the_web_start_rule_is_the_web_commands_own(healthy, monkeypatch):
    from research_desk.web import settings as web_settings

    monkeypatch.setenv('WEB_HOST', '0.0.0.0')
    result = one('web_start')
    assert result.status == PROBLEM
    with pytest.raises(web_settings.WebSettingsError) as exc:
        web_settings.read()
    assert result.detail == f'web 명령이 켜지지 않습니다: {exc.value}'
    assert 'WEB_AUTH_USERS' in result.detail


def test_with_users_the_web_may_open_to_others(healthy, monkeypatch):
    monkeypatch.setenv('WEB_HOST', '0.0.0.0')
    monkeypatch.setenv('WEB_PORT', '9000')
    monkeypatch.setenv('WEB_AUTH_USERS', f'alice:{LOGIN_HASH}')
    result = one('web_start')
    assert result.status == OK
    assert result.detail == ('web 명령이 0.0.0.0:9000에서 켜집니다(로그인 사용자 1명, 바깥에서도 열림 - '
                             '앞단에서 HTTPS로 받으세요)')
    monkeypatch.setenv('WEB_HOST', '127.0.0.1')
    assert one('web_start').detail == 'web 명령이 127.0.0.1:9000에서 켜집니다(로그인 사용자 1명)'


def test_a_broken_login_entry_or_port_stops_the_web(healthy, monkeypatch):
    monkeypatch.setenv('WEB_AUTH_USERS', f'alice:{LOGIN_HASH[:-2]}')
    result = one('web_start')
    assert result.status == PROBLEM and result.detail.startswith('web 명령이 켜지지 않습니다: ')
    assert_no_secrets(result.detail)
    monkeypatch.delenv('WEB_AUTH_USERS')
    monkeypatch.setenv('WEB_PORT', 'eighty')
    result = one('web_start')
    assert result.status == PROBLEM and result.detail.startswith('WEB_PORT가 1~65535의 정수가 아니라서')
    assert 'eighty' not in result.detail


# ── the favorites file ───────────────────────────────────────────────────────

def test_the_favorites_file_may_be_there_or_not_yet(healthy, monkeypatch, tmp_path):
    home_file = Path.home() / '.review_viewer' / 'favorites.json'   # conftest's temp home folder
    assert str(tmp_path) in str(home_file)
    assert one('favorites').detail == f'기본 위치 {home_file}: 아직 없음(관심 기업을 처음 켤 때 만듭니다)'
    home_file.parent.mkdir(parents=True)
    home_file.write_text('{"stocks": []}', encoding='utf-8')
    assert one('favorites').detail == f'기본 위치 {home_file}: 있음'
    monkeypatch.setenv('FAVORITES_PATH', f'  {tmp_path / "volume" / "favorites.json"}  ')
    result = one('favorites', 'web')
    assert result.status == OK
    assert result.detail == (f'FAVORITES_PATH {tmp_path / "volume" / "favorites.json"}: '
                             '아직 없음(관심 기업을 처음 켤 때 만듭니다)')


@pytest.mark.parametrize('setting', [True, False], ids=['FAVORITES_PATH', 'the home file'])
def test_a_favorites_path_that_is_a_folder_is_a_problem(healthy, monkeypatch, tmp_path, setting):
    if setting:
        folder = tmp_path / 'volume'
        monkeypatch.setenv('FAVORITES_PATH', f' {folder} ')
    else:
        folder = Path.home() / '.review_viewer' / 'favorites.json'
    folder.mkdir(parents=True)
    for profile in ('full', 'web'):
        result = run(profile)
        favorites = by_key(result)['favorites']
        assert (favorites.need, favorites.status) == (REQUIRED, PROBLEM)
        assert favorites.detail.startswith('관심 기업 파일 자리가 폴더입니다(')
        assert 'FAVORITES_PATH' in favorites.detail and str(folder) in favorites.detail
        assert result.exit_code == 4
    assert list(folder.iterdir()) == []


# ── AI keys ──────────────────────────────────────────────────────────────────

def test_ai_keys_are_named_never_shown(healthy, monkeypatch):
    assert one('ai_keys').detail == 'OPENAI_API_KEY, ANTHROPIC_API_KEY 있음'
    monkeypatch.delenv('OPENAI_API_KEY')
    assert one('ai_keys').detail == 'ANTHROPIC_API_KEY 있음'
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    result = one('ai_keys')
    assert result.status == PROBLEM and result.need == OPTIONAL
    assert '(codex: 모델만 쓰면 괜찮습니다)' in result.detail


def test_in_a_container_the_analysis_model_cannot_be_codex(healthy, monkeypatch):
    monkeypatch.setenv('LLM_MODEL_PHASE2', 'codex:gpt-6-luna')
    result = one('ai_keys', 'web')
    assert result.status == PROBLEM and 'codex CLI가 없으니 API 모델' in result.detail
    assert one('ai_keys', 'full').status == OK   # on the PC codex is fine


def test_in_a_container_the_analysis_models_key_must_be_there(healthy, monkeypatch):
    monkeypatch.setenv('OPENAI_MODEL_PHASE2', 'claude-sonnet-5-5')
    monkeypatch.delenv('ANTHROPIC_API_KEY')
    result = one('ai_keys', 'web')
    assert result.status == PROBLEM
    assert result.detail == '분석 모델 claude-sonnet-5-5에 필요한 ANTHROPIC_API_KEY가 없습니다. 분석·비교 버튼을 쓰려면 넣으세요'
    monkeypatch.delenv('OPENAI_API_KEY')
    monkeypatch.delenv('OPENAI_MODEL_PHASE2')
    result = one('ai_keys', 'web')   # no key at all: the default model's key is named
    assert result.status == PROBLEM
    assert result.detail == '분석 모델 gpt-6-luna에 필요한 OPENAI_API_KEY가 없습니다. 분석·비교 버튼을 쓰려면 넣으세요'


@pytest.mark.parametrize('blank', [None, ''])
def test_in_a_container_the_default_analysis_models_key_must_be_there(healthy, monkeypatch, blank):
    """LLM_MODEL_PHASE2 unset or empty: the analysis feature uses its default model (gpt-6-luna,
    an OpenAI model), so ANTHROPIC_API_KEY alone does not make the analysis buttons work."""
    if blank is not None:
        monkeypatch.setenv('LLM_MODEL_PHASE2', blank)
    monkeypatch.delenv('OPENAI_API_KEY')
    result = one('ai_keys', 'web')
    assert result.status == PROBLEM
    assert result.detail == '분석 모델 gpt-6-luna에 필요한 OPENAI_API_KEY가 없습니다. 분석·비교 버튼을 쓰려면 넣으세요'
    assert one('ai_keys', 'full').detail == 'ANTHROPIC_API_KEY 있음'   # the PC: any key, as before


# ── Telegram, KIS, codex, git ────────────────────────────────────────────────

@pytest.mark.parametrize('blank', ['', '   '])
def test_a_blank_session_name_means_the_default_session_file(healthy, monkeypatch, blank):
    monkeypatch.setenv('TELEGRAM_SESSION_NAME', blank)
    assert one('telegram').detail == 'API 값 3개와 세션 파일(sessions/samstudy.session) 있음'


def test_telegram_needs_its_values_and_the_session_file(healthy, monkeypatch, tmp_path):
    assert one('telegram').detail == 'API 값 3개와 세션 파일(sessions/samstudy.session) 있음'
    monkeypatch.setenv('TELEGRAM_SESSION_NAME', 'other')
    result = one('telegram')
    assert result.status == PROBLEM and 'sessions/other.session' in result.detail
    (tmp_path / 'sessions' / 'other.session').write_bytes(b'')
    assert one('telegram').status == OK
    monkeypatch.setenv('TELEGRAM_API_ID', 'abc')
    assert one('telegram').detail.startswith('TELEGRAM_API_ID는 숫자')
    monkeypatch.delenv('TELEGRAM_CHANNEL')
    assert one('telegram').detail.startswith('TELEGRAM_CHANNEL 값이 없습니다.')


def test_kis_keys_are_named_and_the_token_file_noted(healthy, monkeypatch):
    assert one('kis').detail == 'KIS_APP_KEY, KIS_APP_SECRET 있음'
    monkeypatch.delenv('KIS_TOKEN_CACHE')
    assert one('kis').detail.endswith('KIS_TOKEN_CACHE가 없어 실행마다 접근 토큰을 새로 받습니다')
    monkeypatch.delenv('KIS_APP_KEY')
    result = one('kis')
    assert result.status == PROBLEM and result.detail.startswith('KIS_APP_KEY 값이 없습니다.')


def test_codex_on_path_or_where_codex_bin_points(healthy, monkeypatch):
    assert one('codex').detail == 'codex CLI 있음(PATH)'
    monkeypatch.setenv('CODEX_BIN', 'D:/tools/codex.exe')
    assert one('codex').status == PROBLEM
    healthy.which['D:/tools/codex.exe'] = 'D:/tools/codex.exe'
    assert one('codex').detail == 'codex CLI 있음(CODEX_BIN)'
    monkeypatch.delenv('CODEX_BIN')
    healthy.which.pop('codex')
    result = one('codex')
    assert result.status == PROBLEM and 'PATH에 없습니다' in result.detail


def test_git_hooks_are_looked_at_only_in_a_clone(healthy):
    assert one('git_hooks').detail == '커밋마다 전체 테스트가 돕니다(core.hooksPath = .githooks)'
    assert healthy.git.calls[-1] == ((['config', '--get', 'core.hooksPath'],), {})
    healthy.git.answer = subprocess.CompletedProcess(['git'], 1, stdout='', stderr='')
    assert one('git_hooks').detail.startswith('커밋 검사가 꺼져 있습니다.')
    healthy.git.answer = subprocess.TimeoutExpired(['git'], checks.GIT_TIMEOUT_S)
    assert one('git_hooks').detail == 'git 설정을 읽지 못했습니다(TimeoutExpired)'
    healthy.which.pop('git')
    assert one('git_hooks').detail.startswith('git이 PATH에 없습니다.')
    (checks.REPOSITORY / '.git').rmdir()
    result = one('git_hooks')
    assert result.status == SKIPPED and result.detail == 'git으로 받은 폴더가 아니라서 보지 않았습니다'


def test_git_runs_read_only_in_the_repository_with_a_time_limit(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(checks.subprocess, 'run', lambda args, **kwargs: seen.append((args, kwargs)))
    REAL_RUN_GIT(['config', '--get', 'core.hooksPath'])
    ((args, kwargs),) = seen
    assert args == ['git', 'config', '--get', 'core.hooksPath']
    assert kwargs['cwd'] == checks.REPOSITORY and kwargs['timeout'] == checks.GIT_TIMEOUT_S
    assert kwargs['stdin'] == subprocess.DEVNULL and kwargs['capture_output']



# ── secrets and writes ───────────────────────────────────────────────────────

def test_no_secret_value_shows_when_everything_fails(healthy, monkeypatch):
    remote_on(monkeypatch)
    monkeypatch.setenv('WEB_HOST', '0.0.0.0')
    monkeypatch.setenv('WEB_AUTH_USERS', f'alice:{LOGIN_HASH}, :{LOGIN_HASH}')
    healthy.rest.answer = 401
    healthy.catalog.answer = db.DBUnreachable('InvalidPasswordError')
    healthy.bucket.answer = pdfstore.StorageUnavailable(
        'PDF 보관소 요청이 실패했습니다: head_bucket (ClientError 403 HTTP 403)')
    for profile in ('full', 'web'):
        result = run(profile)
        assert result.exit_code == 4
        assert_no_secrets(outputs(result))


def _tree(folder: Path) -> dict[str, tuple[int, int]]:
    return {path.relative_to(folder).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in folder.rglob('*')}


@pytest.mark.parametrize('profile', ['full', 'web'])
@pytest.mark.parametrize('state', ['healthy', 'broken'])
def test_doctor_writes_nothing(healthy, monkeypatch, tmp_path, profile, state):
    remote_on(monkeypatch)
    if state == 'broken':
        monkeypatch.setenv('STORAGE_BASE_DIR', str(tmp_path / 'not-yet'))
        monkeypatch.setenv('KRX_CSV_PATH', str(tmp_path / 'no-stock-list.csv'))
        healthy.rest.answer = db.DBUnreachable('ConnectError')
        healthy.catalog.answer = (frozenset(), frozenset())
        checks.FRONTEND_INDEX.unlink()
    before = _tree(tmp_path)
    monkeypatch.setattr(pdfstore, 'check_bucket', REAL_CHECK_BUCKET)
    monkeypatch.setattr(pdfstore, '_build_client', lambda remote, purpose: _AnsweringBucket())
    with pytest.MonkeyPatch.context() as guard:
        attempts = _guard(guard)
        result = run(profile)
        text = outputs(result)
    assert attempts == []
    assert _tree(tmp_path) == before
    assert (result.exit_code == 0) == (state == 'healthy') and text


class _AnsweringBucket:
    def head_bucket(self, **kwargs):
        return {}


def _guard(monkeypatch):
    """Any attempt to write, make, move or delete a file fails (and is recorded). Put up only around
    the run, so pytest's own files stay writable."""
    attempts = []
    real_open, real_os_open = builtins.open, os.open
    writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def guarded_open(file, mode='r', *args, **kwargs):
        if any(flag in mode for flag in 'wax+'):
            attempts.append(('open', str(file), mode))
            raise AssertionError(f'doctor tried to write {file}')
        return real_open(file, mode, *args, **kwargs)

    def guarded_os_open(path, flags, *args, **kwargs):
        if flags & writing:
            attempts.append(('os.open', str(path), flags))
            raise AssertionError(f'doctor tried to write {path}')
        return real_os_open(path, flags, *args, **kwargs)

    def refuse(name):
        def guarded(*args, **kwargs):
            attempts.append((name, args))
            raise AssertionError(f'doctor tried {name}')
        return guarded

    monkeypatch.setattr(builtins, 'open', guarded_open)
    monkeypatch.setattr(io, 'open', guarded_open)   # Path.open / read_bytes go through io.open
    monkeypatch.setattr(os, 'open', guarded_os_open)
    for owner, name in ((os, 'makedirs'), (os, 'mkdir'), (os, 'replace'), (os, 'rename'),
                        (os, 'remove'), (os, 'unlink'), (shutil, 'copyfile'), (shutil, 'rmtree')):
        monkeypatch.setattr(owner, name, refuse(f'{owner.__name__}.{name}'))
    for name in ('mkdir', 'write_text', 'write_bytes', 'touch', 'unlink', 'rename', 'replace'):
        monkeypatch.setattr(Path, name, refuse(f'Path.{name}'))
    return attempts


def test_the_write_guard_catches_every_kind_of_write(tmp_path):
    target = tmp_path / 'x.txt'
    attempts_seen = []
    with pytest.MonkeyPatch.context() as guard:
        attempts = _guard(guard)
        for write in (lambda: target.write_text('x'), lambda: open(target, 'w'),
                      lambda: target.open('a'), lambda: io.open(target, 'r+'),
                      lambda: os.open(target, os.O_CREAT | os.O_WRONLY), lambda: os.makedirs(tmp_path / 'd'),
                      lambda: (tmp_path / 'd').mkdir(), lambda: os.replace(target, tmp_path / 'y')):
            with pytest.raises(AssertionError):
                write()
        attempts_seen = list(attempts)
        assert (tmp_path / 'stocks').exists() is False and target.exists() is False
        assert open(__file__, 'rb').read(3)   # reading is fine
    assert len(attempts_seen) == 8
    assert not target.exists()
