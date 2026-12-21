"""``doctor`` registration (설치 점검): ``python -m research_desk doctor [--profile full|web] [--json]``.

Registering imports nothing heavy; the checks (``checks.py``) and the output (``report.py``) load
only when the command runs. Exit code 0 when every required check of the profile is 정상, 4
otherwise (nothing is ever changed, so 4 is always "not ready").
"""
from __future__ import annotations

import argparse

FULL = 'full'
WEB = 'web'
PROFILES = (FULL, WEB)

DESCRIPTION = ('새로 설치한 PC나 컨테이너에 무엇이 빠졌는지 점검합니다. 아무것도 바꾸지 않습니다'
               '(파일 쓰기, AI·KIS·텔레그램 접속, DB 표의 행 읽기 없음). '
               '필수 점검이 모두 정상이면 종료 코드 0, 아니면 4.')


def register(subparsers) -> argparse.ArgumentParser:
    """Add ``doctor``."""
    parser = subparsers.add_parser('doctor', help='설치 점검(아무것도 바꾸지 않음)', description=DESCRIPTION)
    parser.add_argument('--profile', choices=PROFILES, default=FULL,
                        help='full: 이 PC에서 하는 모든 일(기본) / web: 웹 서버만(컨테이너)')
    parser.add_argument('--json', action='store_true', help='표 대신 JSON 하나로 출력')
    parser.set_defaults(func=run)
    return parser


def run(args: argparse.Namespace) -> int:
    """Run the checks of ``args.profile``, print the table (or the JSON); 0 or 4."""
    from . import checks, report

    result = checks.run_checks(args.profile)
    print(report.as_json(result) if args.json else report.as_table(result), flush=True)
    return result.exit_code
