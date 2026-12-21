# research_desk/doctor/ — 설치 점검 (`python -m research_desk doctor`)

## 맡는 일

- 새로 설치한 PC나 컨테이너에 무엇이 빠졌는지 한 표로 보여 주는 명령 `doctor [--profile full|web] [--json]`. 건강 검진처럼 보기만 한다: 파일을 쓰지 않고, AI·KIS·텔레그램에 접속하지 않고, DB 표의 행을 읽지 않는다(표·함수 이름만 본다).
- `cli.py`: 등록(`register`)과 실행(`run`). 등록은 가볍게 두고, 점검(`checks.py`)과 출력(`report.py`)은 명령이 돌 때만 불러온다.
- `checks.py`: 점검 13개와 프로필 표(`CHECKS` — 점검마다 full·web에서 필수 / 선택 / 보지 않음), 결과(`Result`, `Report`), 종료 코드(필수가 모두 정상이면 0, 아니면 4).
- `names.py`: 앱이 쓰는 표 15개와 DB 함수 4개의 이름(`migrations/*.sql`이 만드는 것). 직접 연결 점검이 DB 목록과 맞춰 본다.
- `report.py`: 사람용 표(한글은 두 칸으로 세어 열을 맞춤)와 `--json`의 JSON 하나.

## 맡지 않는 일

- 고치기. 무엇이 빠졌는지와 고치는 법 한 줄만 말한다. 폴더를 만들거나 `.env`를 쓰거나 마이그레이션을 적용하지 않는다.
- 규칙 자체. 웹이 켜질지는 `web` 칸의 `web/settings.py`(`read()`)가, 관심 기업 파일 자리는 `features/companies/settings.py`가(기능 칸은 import할 수 없어 그 규칙만 베끼고 테스트가 같은지 본다), 종목표 버전은 `domain.stocks`가, 보관소 설정은 `core.pdfstore`가 정한다. 점검은 그 함수를 그대로 부른다 — 규칙을 베끼지 않는다.
- 네트워크·DB 접속 코드. `core.db.rest_status`·`core.db.public_names`·`core.pdfstore.check_bucket`이 맡는다(외부 도구 `httpx`·`asyncpg`·`boto3`는 core에서만 쓴다 — R9).
- 막힌 네트워크 조사. 무엇이 막혔는지는 `scripts/check-network.ps1`이 본다. 점검 문구는 그 스크립트를 가리키기만 한다.

## 늘 지켜야 할 것

- **import 경계(R12).** `core`·`domain`·자기 칸, 그리고 웹 칸에서는 `research_desk.web.settings` 하나만. 그 모듈은 FastAPI 없이 표준 라이브러리·`core.settings`·`web/access.py`만 쓰므로 점검이 웹 서버를 불러오지 않는다. 다른 칸은 `doctor`를 import하지 않는다(입구만 등록 함수를 쓴다). `web.settings`는 점검 함수 안에서 import한다 — 명령 없이 실행할 때 올라오지 않게(`research_desk/tests/test_cli.py`가 본다).
- **아무것도 바꾸지 않는다.** 쓰기·폴더 만들기·파일 옮기기가 없다(`tests/test_checks.py`의 쓰기 막이가 본다). 텔레그램 세션 파일은 있는지만 보고 열지 않는다. `git`은 `config --get core.hooksPath`(읽기)만, 저장소 폴더에서 5초 한도로.
- **비밀 값을 찍지 않는다.** 결과 문장에는 설정 이름만 넣는다. 서비스 키는 모양만 본다: 옛 모양(JWT)이면 가운데 조각에 적힌 역할을 이 PC에서 읽고(네트워크·서명 확인 없음, 읽은 역할도 찍지 않음) `service_role`이 아니거나 `sb_publishable_` 키면 보내지 않고 `문제`다. 역할을 못 읽는 키는 "REST가 답했다"고만 하고 서비스 키라고 말하지 않는다. `https://`가 아닌 주소(이 PC의 `127.0.0.1`·`localhost` 빼고)에는 `core.db.rest_status`가 키를 보내지 않는다. 네트워크 오류는 예외 이름만(core 함수가 주소·키를 지운다). 점검 안에서 예상하지 못한 오류가 나면 그 점검만 `문제`(`점검 중 예상하지 못한 오류가 났습니다(<예외 이름>)`)이고 나머지는 계속 본다 — 예외 문장을 그대로 찍지 않는다.
- **네트워크 점검마다 시간 한도.** REST 5초, 직접 연결 단계마다 5초, 버킷 확인 한 번 5초. 막힌 회사 네트워크에서도 셋이 합쳐 15초 남짓에 `문제`로 끝난다.
- **필수 점검이 `건너뜀`이어도 4다.** 앞의 설정이 없어 보지 못한 것은 정상이 아니다. 선택 점검의 문제는 종료 코드를 바꾸지 않는다.
- **시작할 때 `.env`를 한 번 읽는다**(`core.settings.load_env()`, 이미 있는 환경 변수가 이긴다). `.env`가 없어도 환경 변수만으로 점검한다(컨테이너).
- 표의 앞 세 열(상태·구분·항목)에는 한글과 ASCII만 쓴다. `·` 같은 폭이 애매한 글자는 한국어 콘솔에서 두 칸이 되어 열이 어긋난다(`test_report.py`가 본다). 마지막 열(설명)은 채우지 않으므로 어떤 글자든 된다.

## 이 칸의 방식

- 점검 하나 = `check_<이름>(profile, env_file) -> (상태, 한 줄)` 함수 하나 + `CHECKS`의 한 줄(키, 한국어 항목 이름, full·web에서의 필요). 순서가 출력 순서다. 새 점검을 더하면 `docs/contracts.md`의 "`doctor` 보고" 표와 `docs/operations.md`의 "설치 점검"도 고친다.
- 다른 칸에서 베낀 작은 사실 다섯은 테스트가 원본과 같은지 본다(`tests/test_names.py`): 화면 빌드 경로(`web.app.DEFAULT_DIST`와 그 아래 `assets` 폴더 — 점검이 정상인 것과 실제 웹 앱이 그 폴더로 켜져 화면을 내주는 것이 같은지 폴더 모양마다 본다), 관심 기업 파일 자리(`features.companies.settings.favorites_path`: `FAVORITES_PATH` 앞뒤 빈칸 무시·`~` 풀기, 없으면 홈 폴더의 `.review_viewer/favorites.json`), 텔레그램 세션 파일(`collector.settings`의 `sessions/<이름>` + Telethon의 `.session`, 이름이 비어 있으면 기본 이름 — `collect`가 여는 파일과 같은지 값마다 본다), 분석 기능의 기본 모델(`features.analysis.settings.DEFAULT_MODEL` — `LLM_MODEL_PHASE2`가 없을 때 web의 `ai_keys`가 그 모델의 키를 찾는다), codex 찾기(`core.llm`: `CODEX_BIN`, 없으면 PATH의 `codex`).
- 새 마이그레이션이 표나 DB 함수를 만들면 `names.py`에 더한다. 안 더하면 `tests/test_names.py`가 실패한다(구조 검사의 `TABLE_OWNERS`와 `migrations/*.sql`의 `create table`·`create function`과 맞춰 본다).

## 테스트

- `tests/conftest.py`의 자동 준비 `clean_env`가 점검이 읽는 설정을 모두 지우고, 현재 폴더와 홈 폴더를 임시 폴더로 바꾸고(`./reports`, `sessions/`, 종목표 기본 경로, 관심 기업 기본 파일이 실제 파일에 닿지 않게), 화면 빌드 경로와 저장소 폴더를 임시 폴더로 돌리고, 바깥으로 나가는 길(REST 확인, DB 목록 읽기, 버킷 확인, `git`, PATH 찾기)을 모두 "거절하고 기록하는 가짜"로 바꾼다. 테스트가 답을 정해 준 길만 열린다. 답 없이 불린 길이 있으면 테스트 끝에 실패한다.
- `healthy` 준비는 full 프로필의 모든 점검이 정상이 되게 가짜 비밀 값(`SECRETS`)과 파일을 깔아 둔다. 출력(표와 JSON)에 그 값이 하나도 나오지 않는지 본다.
- 실제 `.env`·DB·버킷·텔레그램에 닿는 테스트를 만들지 않는다. 손으로 돌려 볼 때는 손으로 만든 환경(가짜 값, 닫힌 로컬 포트)에서 `research_desk.core.settings.ENV_FILE_ENABLED = False`로 둔 뒤 `research_desk.cli.main(['doctor', …])`을 부른다.
