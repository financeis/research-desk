"""doctor's output and command: the Korean table lines up by display width, ``--json`` is one
object, ``python -m research_desk doctor`` returns 0 or 4, and no secret value is printed."""
from __future__ import annotations

import json

import pytest

from research_desk.cli import main
from research_desk.doctor import checks, report
from research_desk.doctor.checks import OK, OPTIONAL, PROBLEM, REQUIRED, SKIPPED, Report, Result
from research_desk.doctor.tests.conftest import assert_no_secrets


def test_display_width_counts_hangul_as_two_columns():
    assert report.display_width('정상') == 4
    assert report.display_width('건너뜀') == 6
    assert report.display_width('DB 연결(REST)') == 13
    assert report.display_width('codex CLI') == 9
    assert report.pad('문제', 6) == '문제  '
    assert report.pad('codex CLI', 4) == 'codex CLI'


SAMPLE = Report(profile='full', env_file=False, results=(
    Result('settings', '설정 값', REQUIRED, OK, 'SUPABASE_URL 있음'),
    Result('db_rest', 'DB 연결(REST)', REQUIRED, PROBLEM, 'Supabase REST에 닿지 못했습니다(ConnectError).'),
    Result('codex', 'codex CLI', OPTIONAL, PROBLEM, 'codex CLI가 PATH에 없습니다.'),
    Result('git_hooks', 'git 커밋 검사', checks.OFF, SKIPPED, 'web 프로필에서는 보지 않습니다'),
))


def test_the_table_lines_up_by_display_width():
    lines = report.as_table(SAMPLE).splitlines()
    assert lines[0] == 'Research Desk 설치 점검 (프로필: full, .env 파일: 없음(환경 변수만))'
    body = lines[2:2 + 2 + len(SAMPLE.results)]
    starts = set()
    for line, detail in zip(body, ['설명', '----', *(r.detail for r in SAMPLE.results)]):
        assert line.endswith(detail)
        starts.add(report.display_width(line[:-len(detail)]))
    assert len(starts) == 1   # the detail column starts at the same console column on every line
    assert body[2].startswith('정상    필수  설정 값')
    assert body[5].startswith('건너뜀  -     git 커밋 검사')


def test_the_table_ends_with_the_verdict():
    text = report.as_table(SAMPLE)
    assert text.splitlines()[-2] == ('결과: 필수 점검 2개 중 1개가 정상이 아닙니다(DB 연결(REST)). '
                                     '준비 안 됨(종료 코드 4)')
    assert text.splitlines()[-1] == '선택 점검의 문제 1개는 그 일을 이 PC에서 하지 않으면 그대로 둬도 됩니다'
    ready = Report(profile='web', env_file=True, results=SAMPLE.results[:1])
    assert report.as_table(ready).splitlines()[-1] == '결과: 필수 점검 1개가 모두 정상입니다. 준비됨(종료 코드 0)'
    assert '.env 파일: 읽음' in report.as_table(ready).splitlines()[0]


def test_the_json_is_one_object_with_every_check():
    data = json.loads(report.as_json(SAMPLE))
    assert data == {
        'profile': 'full', 'env_file': False, 'ready': False, 'exit_code': 4,
        'checks': [
            {'key': 'settings', 'title': '설정 값', 'need': 'required', 'status': 'ok',
             'status_label': '정상', 'detail': 'SUPABASE_URL 있음'},
            {'key': 'db_rest', 'title': 'DB 연결(REST)', 'need': 'required', 'status': 'problem',
             'status_label': '문제', 'detail': 'Supabase REST에 닿지 못했습니다(ConnectError).'},
            {'key': 'codex', 'title': 'codex CLI', 'need': 'optional', 'status': 'problem',
             'status_label': '문제', 'detail': 'codex CLI가 PATH에 없습니다.'},
            {'key': 'git_hooks', 'title': 'git 커밋 검사', 'need': 'off', 'status': 'skipped',
             'status_label': '건너뜀', 'detail': 'web 프로필에서는 보지 않습니다'},
        ]}


def test_padded_columns_hold_no_ambiguous_width_sign():
    import unicodedata

    for check in checks.CHECKS:
        assert not [ch for ch in check.title if unicodedata.east_asian_width(ch) == 'A'], check.title
    for label in (*checks.STATUS_LABELS.values(), *checks.NEED_LABELS.values(), *report.HEADER):
        assert not [ch for ch in label if unicodedata.east_asian_width(ch) == 'A'], label


# ── the command ──────────────────────────────────────────────────────────────

def test_the_command_prints_the_table_and_returns_0_when_ready(healthy, capsys):
    assert main(['doctor']) == 0
    out, err = capsys.readouterr()
    assert out.startswith('Research Desk 설치 점검 (프로필: full, ')
    assert '결과: 필수 점검 8개가 모두 정상입니다. 준비됨(종료 코드 0)' in out
    assert err == ''
    assert_no_secrets(out)


def test_the_command_returns_4_when_a_required_check_fails(healthy, monkeypatch, capsys):
    monkeypatch.delenv('SUPABASE_SERVICE_KEY')
    assert main(['doctor', '--profile', 'web']) == 4
    out, _ = capsys.readouterr()
    assert '준비 안 됨(종료 코드 4)' in out
    assert_no_secrets(out)


@pytest.mark.parametrize('profile', ['full', 'web'])
def test_the_command_prints_json(healthy, capsys, profile):
    assert main(['doctor', '--json', '--profile', profile]) == 0
    out, err = capsys.readouterr()
    data = json.loads(out)
    assert data['profile'] == profile and data['ready'] is True and data['exit_code'] == 0
    assert [c['key'] for c in data['checks']] == [c.key for c in checks.CHECKS]
    assert err == ''
    assert_no_secrets(out)


@pytest.mark.parametrize('argv', [['doctor', '--profile', 'everything'], ['doctor', 'extra'],
                                  ['doctor', '--profile']])
def test_bad_arguments_are_a_usage_error(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert out == '' and err.startswith('usage: research_desk')
