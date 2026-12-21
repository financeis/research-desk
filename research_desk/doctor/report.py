"""How ``doctor`` prints its report: a Korean table for people, or one JSON object (``--json``).

The table pads its columns by display width: a Hangul (East Asian wide or full-width) character
takes two columns in a Windows console, everything else one. Padded columns hold only Hangul and
ASCII (no ambiguous-width signs such as ·), so they line up in a Korean console too; the last
column (the detail line) is never padded.
"""
from __future__ import annotations

import json
import unicodedata

from .checks import Report

HEADER = ('상태', '구분', '항목', '설명')


def display_width(text: str) -> int:
    """Columns ``text`` takes in a console: 2 for a wide or full-width character, else 1."""
    return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in text)


def pad(text: str, width: int) -> str:
    """``text`` followed by spaces up to ``width`` display columns."""
    return text + ' ' * max(0, width - display_width(text))


def as_table(report: Report) -> str:
    rows = [(r.status_label, r.need_label, r.title, r.detail) for r in report.results]
    widths = [max(display_width(row[i]) for row in [HEADER, *rows]) for i in range(3)]

    def line(cells) -> str:
        return '  '.join([*(pad(cell, width) for cell, width in zip(cells, widths)), cells[3]]).rstrip()

    env_file = '읽음' if report.env_file else '없음(환경 변수만)'
    out = [f'Research Desk 설치 점검 (프로필: {report.profile}, .env 파일: {env_file})', '',
           line(HEADER), line(['-' * w for w in widths] + ['-' * 4])]
    out += [line(row) for row in rows]
    required = [r for r in report.results if r.need == 'required']
    optional_problems = [r for r in report.results if r.need == 'optional' and r.status != 'ok']
    out.append('')
    if report.ready:
        out.append(f'결과: 필수 점검 {len(required)}개가 모두 정상입니다. 준비됨(종료 코드 {report.exit_code})')
    else:
        failed = ', '.join(r.title for r in report.not_ready)
        out.append(f'결과: 필수 점검 {len(required)}개 중 {len(report.not_ready)}개가 정상이 아닙니다({failed}). '
                   f'준비 안 됨(종료 코드 {report.exit_code})')
    if optional_problems:
        out.append(f'선택 점검의 문제 {len(optional_problems)}개는 그 일을 이 PC에서 하지 않으면 그대로 둬도 됩니다')
    return '\n'.join(out)


def as_json(report: Report) -> str:
    return json.dumps({
        'profile': report.profile,
        'env_file': report.env_file,
        'ready': report.ready,
        'exit_code': report.exit_code,
        'checks': [{'key': r.key, 'title': r.title, 'need': r.need, 'status': r.status,
                    'status_label': r.status_label, 'detail': r.detail} for r in report.results],
    }, ensure_ascii=False, indent=2)
