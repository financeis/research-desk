"""The checks of ``doctor`` (설치 점검). Each one looks, changes nothing and gives one ``Result``.

Nothing here writes a file, calls AI, KIS or Telegram, or reads a row of a table. The network
checks have a time limit each: the DB over REST (``core.db.REST_CHECK_TIMEOUT_S``), the direct DB
connection (``core.db.CATALOG_TIMEOUT_S``), the PDF bucket (``core.pdfstore`` PROBE client: one
try, 5 s waits). So a blocked network gives 문제 in seconds instead of hanging. A result names
settings, never their values; an unexpected error in a check is that check's 문제 with the error's
class name only, and the other checks still run.

The web start rule is the ``web`` command's own (``research_desk.web.settings.read``, imported
when that check runs): the only module outside ``core`` and ``domain`` this area may import
(structure rule R12). Four small facts are copied because their areas are off limits here; a test
keeps each equal to its source: the screen build path (``web.app.DEFAULT_DIST``, with the
``assets`` folder the app mounts — 정상 exactly when the app starts and serves it), the favorites
file (``features.companies.settings.favorites_path``), the Telegram session file
(``collector.settings``: ``sessions/<TELEGRAM_SESSION_NAME, default samstudy>`` plus Telethon's
``.session``), and the codex lookup (``core.llm``: ``CODEX_BIN``, else PATH).
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from research_desk.core import db, llm, pdfstore, settings
from research_desk.domain.stocks import (
    VERSION_INVALID,
    VERSION_MISMATCH,
    VERSION_MISSING,
    StockList,
    StockListError,
)

from . import names
from .cli import FULL, PROFILES, WEB

OK, PROBLEM, SKIPPED = 'ok', 'problem', 'skipped'
STATUS_LABELS = {OK: '정상', PROBLEM: '문제', SKIPPED: '건너뜀'}
REQUIRED, OPTIONAL, OFF = 'required', 'optional', 'off'
NEED_LABELS = {REQUIRED: '필수', OPTIONAL: '선택', OFF: '-'}
EXIT_READY, EXIT_NOT_READY = 0, 4

REPOSITORY = Path(__file__).resolve().parents[2]
FRONTEND_INDEX = REPOSITORY / 'frontend' / 'dist' / 'index.html'
FRONTEND_ASSETS = 'assets'   # the folder next to index.html that the web app mounts at /assets
FAVORITES_SETTING = 'FAVORITES_PATH'
FAVORITES_HOME_FILE = ('.review_viewer', 'favorites.json')   # under the home folder when unset
SESSIONS_DIR = Path('sessions')
DEFAULT_SESSION_NAME = 'samstudy'
SESSION_EXTENSION = '.session'
HOOKS_PATH = '.githooks'
GIT_TIMEOUT_S = 5

DB_SETTINGS = {FULL: ('SUPABASE_URL', 'SUPABASE_SERVICE_KEY', 'SUPABASE_DB_URL'),
               WEB: ('SUPABASE_URL', 'SUPABASE_SERVICE_KEY')}
SERVICE_ROLE = 'service_role'                # the role an old-style (JWT) service key says it has
PUBLISHABLE_KEY_PREFIX = 'sb_publishable_'   # Supabase's new public key: never the service key
_BASE64URL = re.compile(r'[A-Za-z0-9_-]+')
WRONG_KIND_OF_KEY = ('서비스 키 자리에 다른 종류의 키가 들어 있습니다. SUPABASE_SERVICE_KEY에 Supabase 설정의 '
                     'service_role 키(또는 secret 키)를 넣으세요')
AI_KEYS = ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY')
ANALYSIS_ROLE = 'PHASE2'   # LLM_MODEL_PHASE2: the web app's analysis and comparison model
DEFAULT_ANALYSIS_MODEL = 'gpt-6-luna'   # features.analysis.settings.DEFAULT_MODEL (a test keeps them equal)
TELEGRAM_SETTINGS = ('TELEGRAM_API_ID', 'TELEGRAM_API_HASH', 'TELEGRAM_CHANNEL')
KIS_KEYS = ('KIS_APP_KEY', 'KIS_APP_SECRET')
NETWORK_HINT = '네트워크가 막혔는지는 scripts/check-network.ps1로 볼 수 있습니다'
SETTINGS_FIRST = '위 "설정 값"부터 고치세요'


@dataclass(frozen=True)
class Result:
    key: str
    title: str
    need: str      # REQUIRED / OPTIONAL / OFF (not looked at in this profile)
    status: str    # OK / PROBLEM / SKIPPED
    detail: str    # one Korean line: what was found, or how to fix it

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def need_label(self) -> str:
        return NEED_LABELS[self.need]


@dataclass(frozen=True)
class Report:
    profile: str
    env_file: bool                 # a .env file was found and read
    results: tuple[Result, ...]

    @property
    def not_ready(self) -> list[Result]:
        """The required checks that are not 정상."""
        return [r for r in self.results if r.need == REQUIRED and r.status != OK]

    @property
    def ready(self) -> bool:
        return not self.not_ready

    @property
    def exit_code(self) -> int:
        return EXIT_READY if self.ready else EXIT_NOT_READY


# ── small helpers ────────────────────────────────────────────────────────────

def _value(name: str) -> str:
    return (settings.optional(name) or '').strip()


def _missing(names_: tuple[str, ...]) -> list[str]:
    return [name for name in names_ if not _value(name)]


Outcome = tuple[str, str]


# ── the checks ───────────────────────────────────────────────────────────────

def check_settings(profile: str, env_file: bool) -> Outcome:
    needed = DB_SETTINGS[profile]
    missing = _missing(needed)
    if missing:
        return PROBLEM, (f'{", ".join(missing)} 값이 없습니다. .env 파일이나 환경 변수에 넣으세요'
                         '(이름은 .env.example 참고)')
    source = '.env 파일과 환경 변수' if env_file else '환경 변수(.env 파일 없음)'
    return OK, f'{", ".join(needed)} 있음({source}에서 읽음)'


def key_role(key: str) -> Optional[str]:
    """The ``role`` an old-style Supabase key (a JWT: three dot-separated base64url parts) says it
    has, read here from its middle part: no network, no signature check. None when the key is not
    shaped like that or says no role (the new ``sb_secret_…`` keys, anything else). Never printed."""
    parts = key.split('.')
    if len(parts) != 3 or not all(_BASE64URL.fullmatch(part) for part in parts):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + '=' * (-len(parts[1]) % 4)))
    except ValueError:   # not base64, not UTF-8, not JSON
        return None
    if not isinstance(payload, dict) or 'role' not in payload:
        return None
    return str(payload['role'])


def check_db_rest(profile: str, env_file: bool) -> Outcome:
    url, key = _value('SUPABASE_URL'), _value('SUPABASE_SERVICE_KEY')
    if not url or not key:
        return SKIPPED, f'SUPABASE_URL·SUPABASE_SERVICE_KEY가 없어 보지 못했습니다. {SETTINGS_FIRST}'
    role = key_role(key)
    if key.startswith(PUBLISHABLE_KEY_PREFIX) or (role is not None and role != SERVICE_ROLE):
        return PROBLEM, WRONG_KIND_OF_KEY   # the key is not sent anywhere
    try:
        status = db.rest_status(url, key)
    except db.DBUnreachable as exc:
        return PROBLEM, (f'Supabase REST에 닿지 못했습니다({exc}). SUPABASE_URL과 네트워크를 확인하세요. '
                         f'{NETWORK_HINT}')
    if status == 200:
        if role == SERVICE_ROLE:
            return OK, 'Supabase REST가 서비스 키로 답했습니다'
        return OK, 'Supabase REST가 답했습니다'   # the key's kind cannot be read from the key
    if status in (401, 403):
        return PROBLEM, (f'Supabase가 키를 거부했습니다(HTTP {status}). SUPABASE_SERVICE_KEY에 service_role '
                         '키(또는 secret 키)를 넣으세요')
    return PROBLEM, (f'Supabase REST가 예상과 다르게 답했습니다(HTTP {status}). '
                     'SUPABASE_URL이 https://<프로젝트>.supabase.co 모양인지 확인하세요')


def check_db_direct(profile: str, env_file: bool) -> Outcome:
    url = _value('SUPABASE_DB_URL')
    if not url:
        return SKIPPED, f'SUPABASE_DB_URL이 없어 보지 못했습니다. {SETTINGS_FIRST}'
    try:
        tables, functions = asyncio.run(db.public_names(url))
    except db.DBUnreachable as exc:
        return PROBLEM, (f'DB에 직접 연결하지 못했습니다({exc}). SUPABASE_DB_URL(풀러 주소, 포트 6543, '
                         f'비밀번호)과 네트워크를 확인하세요. {NETWORK_HINT}')
    missing_tables = [name for name in names.TABLES if name not in tables]
    missing_functions = [name for name in names.FUNCTIONS if name not in functions]
    if missing_tables or missing_functions:
        parts = []
        if missing_tables:
            parts.append('표 ' + ', '.join(missing_tables))
        if missing_functions:
            parts.append('DB 함수 ' + ', '.join(missing_functions))
        return PROBLEM, (f'연결은 되지만 없는 것이 있습니다: {" / ".join(parts)}. '
                         'migrations/의 SQL을 번호 순서대로 적용하세요')
    return OK, f'연결됨. 필요한 표 {len(names.TABLES)}개와 DB 함수 {len(names.FUNCTIONS)}개가 모두 있습니다'


def check_stock_list(profile: str, env_file: bool) -> Outcome:
    try:
        stocks = StockList.load(settings.krx_csv_path())
    except StockListError as exc:
        return PROBLEM, f'종목표를 읽지 못했습니다: {exc}. KRX_CSV_PATH를 확인하세요'
    check = stocks.verify()
    if check.ok:
        return OK, f'{check.version}, {len(stocks.entries)}종목. 버전 정보와 내용이 맞습니다'
    reason = {
        VERSION_MISSING: '종목표 옆에 버전 정보 파일이 없습니다',
        VERSION_INVALID: '버전 정보 파일을 읽을 수 없습니다',
        VERSION_MISMATCH: f'종목표 내용이 버전 정보({check.version})와 다릅니다',
    }.get(check.reason, '버전 정보가 맞지 않습니다')
    return PROBLEM, (f'{reason}. 종목표가 맞다면 python -m research_desk stocks set-version '
                     '--as-of <자료 기준일>로 버전 정보를 고치세요')


def check_pdf_store(profile: str, env_file: bool) -> Outcome:
    folder = settings.storage_base_dir()
    if folder.exists() and not folder.is_dir():
        return PROBLEM, f'STORAGE_BASE_DIR({folder})가 폴더가 아니라 파일입니다. 폴더 경로로 고치세요'
    if not folder.is_dir():
        return PROBLEM, (f'PDF 저장 폴더(STORAGE_BASE_DIR, 지금 {folder})가 없습니다. '
                         '경로를 고치거나 그 폴더를 만드세요')
    try:
        if pdfstore.remote_settings() is None:
            return OK, f'저장 폴더 {folder} 있음. 원격 보관소는 꺼져 있습니다(STORAGE_REMOTE 비어 있음)'
        pdfstore.check_bucket()
    except pdfstore.StorageConfigError as exc:
        return PROBLEM, f'{exc}. .env의 STORAGE_REMOTE·STORAGE_S3_* 값을 고치세요'
    except pdfstore.StorageUnavailable as exc:
        return PROBLEM, (f'{exc}. STORAGE_S3_ENDPOINT·STORAGE_S3_BUCKET과 키 권한, 네트워크를 확인하세요. '
                         f'{NETWORK_HINT}')
    return OK, f'저장 폴더 {folder} 있음. 원격 보관소 버킷이 답했습니다'


def check_frontend(profile: str, env_file: bool) -> Outcome:
    # What the web app needs to start and serve the screen: index.html, and the assets folder it
    # mounts at /assets whenever dist exists (without it the web command stops as it starts).
    if not FRONTEND_INDEX.is_file():
        return PROBLEM, ('화면 빌드(frontend/dist/index.html)가 없습니다. frontend 폴더에서 npm ci와 '
                         'npm run build를 실행하세요(scripts/start-workspace.ps1도 빌드합니다)')
    if not (FRONTEND_INDEX.parent / FRONTEND_ASSETS).is_dir():
        return PROBLEM, ('화면 빌드가 덜 됐습니다(frontend/dist/assets 폴더가 없어 web 명령이 켜지다 멈춥니다). '
                         'frontend 폴더에서 npm run build를 끝까지 다시 실행하세요'
                         '(scripts/start-workspace.ps1도 빌드합니다)')
    return OK, 'frontend/dist/index.html과 frontend/dist/assets 폴더 있음'


def check_web_start(profile: str, env_file: bool) -> Outcome:
    # The web command's own rule (structure rule R12 allows this one module): no FastAPI loads.
    from research_desk.web import settings as web_settings

    try:
        chosen = web_settings.read()
    except web_settings.WebSettingsError as exc:
        return PROBLEM, f'web 명령이 켜지지 않습니다: {exc}'
    except ValueError:
        return PROBLEM, 'WEB_PORT가 1~65535의 정수가 아니라서 web 명령이 켜지지 않습니다. WEB_PORT를 고치거나 지우세요'
    if not chosen.login:
        who = '로그인 없음, 이 PC에서만 열림'
    elif chosen.host in web_settings.LOOPBACK_BINDS:
        who = f'로그인 사용자 {len(chosen.users)}명'
    else:
        who = f'로그인 사용자 {len(chosen.users)}명, 바깥에서도 열림 - 앞단에서 HTTPS로 받으세요'
    return OK, f'web 명령이 {chosen.host}:{chosen.port}에서 켜집니다({who})'


def favorites_path() -> Path:
    """The favorites file the web app uses (``features.companies.settings.favorites_path``):
    ``FAVORITES_PATH`` (spaces left out, ``~`` expanded), else ``~/.review_viewer/favorites.json``."""
    raw = _value(FAVORITES_SETTING)
    return Path(raw).expanduser() if raw else Path.home().joinpath(*FAVORITES_HOME_FILE)


def check_favorites(profile: str, env_file: bool) -> Outcome:
    path = favorites_path()   # looked at, never opened
    where = FAVORITES_SETTING if _value(FAVORITES_SETTING) else '기본 위치'
    if path.is_dir():
        return PROBLEM, (f'관심 기업 파일 자리가 폴더입니다({where} {path}). 이대로면 웹앱의 기업 목록이 '
                         f'열리지 않습니다. {FAVORITES_SETTING}에 파일 경로(예: .../favorites.json)를 넣거나 '
                         '그 폴더를 치우세요')
    if path.is_file():
        return OK, f'{where} {path}: 있음'
    return OK, f'{where} {path}: 아직 없음(관심 기업을 처음 켤 때 만듭니다)'


def check_ai_keys(profile: str, env_file: bool) -> Outcome:
    present = [name for name in AI_KEYS if _value(name)]
    if profile == WEB:
        # The analysis feature's model: LLM_MODEL_PHASE2, else its default (an API model).
        model = settings.model_name(ANALYSIS_ROLE, DEFAULT_ANALYSIS_MODEL).strip() or DEFAULT_ANALYSIS_MODEL
        if llm.is_codex(model):
            return PROBLEM, (f'분석 모델(LLM_MODEL_PHASE2)이 {model}입니다. 컨테이너에는 codex CLI가 없으니 '
                             'API 모델(예: gpt-6-luna)로 바꾸고 그 키를 넣으세요')
        needed = llm.api_key_env(model)
        if not _value(needed):
            return PROBLEM, f'분석 모델 {model}에 필요한 {needed}가 없습니다. 분석·비교 버튼을 쓰려면 넣으세요'
    if present:
        return OK, f'{", ".join(present)} 있음'
    return PROBLEM, ('AI 키(OPENAI_API_KEY, ANTHROPIC_API_KEY)가 없습니다. 쓰는 모델의 키를 넣으세요'
                     '(codex: 모델만 쓰면 괜찮습니다)')


def session_file() -> Path:
    """The Telegram session file ``collect`` uses (Telethon adds ``.session``). A blank
    ``TELEGRAM_SESSION_NAME`` is the default name; any other value is used as it is."""
    name = settings.optional('TELEGRAM_SESSION_NAME')
    if name is None or not name.strip():
        name = DEFAULT_SESSION_NAME
    base = str(SESSIONS_DIR / name)
    return Path(base if base.endswith(SESSION_EXTENSION) else base + SESSION_EXTENSION)


def check_telegram(profile: str, env_file: bool) -> Outcome:
    missing = _missing(TELEGRAM_SETTINGS)
    if missing:
        return PROBLEM, f'{", ".join(missing)} 값이 없습니다. 수집(collect)을 이 PC에서 돌리려면 넣으세요'
    if not _value('TELEGRAM_API_ID').isdigit():
        return PROBLEM, 'TELEGRAM_API_ID는 숫자(my.telegram.org의 api_id)여야 합니다'
    path = session_file()
    if not path.is_file():   # looked at, never opened
        return PROBLEM, (f'텔레그램 로그인 세션 파일({path.as_posix()})이 없습니다. 쓰던 PC에서 옮겨 오거나, '
                         '저장소 루트에서 collect를 한 번 실행해 로그인하세요')
    return OK, f'API 값 3개와 세션 파일({path.as_posix()}) 있음'


def check_kis(profile: str, env_file: bool) -> Outcome:
    missing = _missing(KIS_KEYS)
    if missing:
        return PROBLEM, (f'{", ".join(missing)} 값이 없습니다. 매일 주가·수급 갱신(prices update, flows update)을 '
                         '이 PC에서 돌리려면 넣으세요')
    note = '' if settings.kis_token_cache() else '. KIS_TOKEN_CACHE가 없어 실행마다 접근 토큰을 새로 받습니다'
    return OK, f'{", ".join(KIS_KEYS)} 있음{note}'


def codex_path() -> Optional[str]:
    """The codex CLI ``core.llm`` would run: ``CODEX_BIN`` if it can be found, else ``codex`` on PATH."""
    configured = _value('CODEX_BIN')
    return shutil.which(configured) if configured else shutil.which('codex')


def check_codex(profile: str, env_file: bool) -> Outcome:
    if codex_path():
        return OK, 'codex CLI 있음' + ('(CODEX_BIN)' if _value('CODEX_BIN') else '(PATH)')
    if _value('CODEX_BIN'):
        return PROBLEM, 'CODEX_BIN이 가리키는 codex CLI를 찾지 못했습니다. 경로를 고치세요'
    return PROBLEM, ('codex CLI가 PATH에 없습니다. codex: 모델을 쓰려면 설치하고 codex login을 하세요'
                     '(API 모델만 쓰면 괜찮습니다)')


def _run_git(arguments: list[str]) -> subprocess.CompletedProcess:
    """``git <arguments>`` in the repository folder: read-only questions, 5 s at most."""
    return subprocess.run(['git', *arguments], cwd=REPOSITORY, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT_S)


def check_git_hooks(profile: str, env_file: bool) -> Outcome:
    if not (REPOSITORY / '.git').exists():
        return SKIPPED, 'git으로 받은 폴더가 아니라서 보지 않았습니다'
    if shutil.which('git') is None:
        return PROBLEM, 'git이 PATH에 없습니다. Git for Windows를 설치하세요'
    try:
        answer = _run_git(['config', '--get', 'core.hooksPath'])
    except (OSError, subprocess.SubprocessError) as exc:
        return PROBLEM, f'git 설정을 읽지 못했습니다({type(exc).__name__})'
    value = answer.stdout.strip()
    if value and (REPOSITORY / value).resolve() == (REPOSITORY / HOOKS_PATH).resolve():
        return OK, '커밋마다 전체 테스트가 돕니다(core.hooksPath = .githooks)'
    return PROBLEM, '커밋 검사가 꺼져 있습니다. 저장소 루트에서 git config core.hooksPath .githooks를 실행하세요'


# ── the table ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Check:
    key: str
    title: str
    needs: dict          # profile → REQUIRED / OPTIONAL / OFF
    run: Callable[[str, bool], Outcome]


def _needs(full: str, web: str) -> dict:
    return {FULL: full, WEB: web}


CHECKS = (
    Check('settings', '설정 값', _needs(REQUIRED, REQUIRED), check_settings),
    Check('db_rest', 'DB 연결(REST)', _needs(REQUIRED, REQUIRED), check_db_rest),
    Check('db_direct', 'DB 직접 연결과 표', _needs(REQUIRED, OFF), check_db_direct),
    Check('stock_list', '종목표 버전', _needs(REQUIRED, REQUIRED), check_stock_list),
    Check('pdf_store', 'PDF 보관소', _needs(REQUIRED, REQUIRED), check_pdf_store),
    Check('frontend', '화면 빌드', _needs(REQUIRED, REQUIRED), check_frontend),
    Check('web_start', '웹 시작 규칙', _needs(REQUIRED, REQUIRED), check_web_start),
    Check('favorites', '관심 기업 파일', _needs(REQUIRED, REQUIRED), check_favorites),
    Check('ai_keys', 'AI 키', _needs(OPTIONAL, OPTIONAL), check_ai_keys),
    Check('telegram', '텔레그램', _needs(OPTIONAL, OFF), check_telegram),
    Check('kis', 'KIS 키', _needs(OPTIONAL, OFF), check_kis),
    Check('codex', 'codex CLI', _needs(OPTIONAL, OFF), check_codex),
    Check('git_hooks', 'git 커밋 검사', _needs(OPTIONAL, OFF), check_git_hooks),
)


def run_checks(profile: str = FULL) -> Report:
    """Read ``.env`` (variables already set win), then run every check of ``profile`` in order."""
    if profile not in PROFILES:
        raise ValueError(f'unknown doctor profile: {profile!r}')
    env_file = settings.load_env() is not None
    results = []
    for check in CHECKS:
        need = check.needs[profile]
        if need == OFF:
            results.append(Result(check.key, check.title, need, SKIPPED,
                                  f'{profile} 프로필에서는 보지 않습니다'))
            continue
        try:
            status, detail = check.run(profile, env_file)
        except Exception as exc:   # one check's surprise must not hide the others
            status, detail = PROBLEM, f'점검 중 예상하지 못한 오류가 났습니다({type(exc).__name__})'
        results.append(Result(check.key, check.title, need, status, detail))
    return Report(profile=profile, env_file=env_file, results=tuple(results))
