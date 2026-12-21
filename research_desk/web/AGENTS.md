# research_desk/web/ — 웹 서버 조립(공통 장치·오류 응답·화면 파일·기능 등록 목록)과 `web` 명령

## 맡는 일

- `create_app(dist=None, *, allowed_hosts=None, own_origins=None, added_origins=(), users=None)`(`app.py`): FastAPI 앱 하나에 공통 장치, 오류 응답, `/api/health`, 기능 라우터(`FEATURES` 순서), 화면 파일을 붙인다. 이름 붙은 인자는 `web` 명령이 웹 설정에서 넘기고, 없으면 예전 앱 그대로다.
- 웹 설정(`settings.py`): `WEB_HOST`·`WEB_PORT`·`WEB_ALLOWED_HOSTS`·`WEB_ALLOWED_ORIGINS`·`WEB_AUTH_USERS`를 `web` 명령이 켤 때 읽고(`read()`), 하나하나 검사하고, 로그인 없이 바깥에 여는 조합을 거절한다(`build()`). import할 때도 `create_app()`도 읽지 않는다.
- `FEATURES`: 기능 등록 목록. 웹 주소가 있는 기능은 여기 이름 하나로 앱에 연결된다. 지금 순서는 `companies, reports, compare, coverage, review, peers, freshness, flows`다.
- `feature_router(feature)`: 기능 창구에서 라우터를 받는 한 가지 방법. 창구에 `web_router`가 있으면 그것을 불러 받고, 없으면 `feature.router`를 쓴다.
- `web` 명령(`server.py`): `python -m research_desk web [--view reports|market|review]`, 그리고 서버 없이 로그인 항목 한 줄을 만드는 `web --hash-password <이름>`.
- 직접 맡는 주소: `GET /api/health`, `GET /`, `/assets/*`, `GET /openapi.json`.
- 웹 입구 한 곳의 보안 장치(허용 호스트, 다른 출처의 쓰기 거절, 로그인). 로그인(HTTP Basic, `BasicLogin`)은 `create_app(users=…)`로 사용자를 받았을 때만 붙는다. 기능마다 따로 접근 제어를 붙이지 않는다.
- 접근 규칙 가운데 FastAPI가 필요 없는 부분(`access.py`, 표준 라이브러리만): 로그인 항목 `이름:해시`의 모양과 읽기(`parse_users`), scrypt 해시 만들기·확인(`hash_password`·`verify`), Basic 머리글 읽기(`basic_credentials`).

## 맡지 않는 일

- 업무 처리를 하지 않는다. DB·표·AI·PDF를 다루지 않는다(`R11 표 주인`, `R9 외부 도구`). 기능 사이를 잇지도 않는다. 검토 뒤 커버리지 캐시 비우기 같은 연결은 그 기능이 상대 창구를 부른다.
- 기능은 공개 창구(`from research_desk.features import companies`)로만 import한다. 하위 모듈(`research_desk.features.companies.service` 등)이나 `collector`·`tagger`를 import하면 `R7 web` 위반이다. `cli`·`__main__`도 import하지 않는다(`R8 입구`).
- 기능 준비(설정 읽기·연결·종목표 읽기)는 각 기능이 처음 쓰일 때 한다. 앱을 만들 때 하지 않는다.
- 화면 코드는 `frontend/`에 있다. web은 빌드 결과 `frontend/dist`만 내준다. 빌드는 `scripts/start-workspace.ps1`이 하거나 `cd frontend && npm run build`로 한다. `start-workspace.ps1`은 빌드 뒤 `python -m research_desk web`을 돌리고 그 종료 코드(0·1·4)로 끝난다 — 시작 거절(4)을 감싼 쪽이 볼 수 있게. `[CmdletBinding()]`이라 모르는 인자는 아무것도 실행하지 않고 실패한다(없으면 `-Python <가짜>`가 `$args`로 빠지고 진짜 `.venv` 서버가 뜬다). `$ErrorActionPreference`는 `run-prices.ps1`처럼 `Continue`다 — `Stop`이면 PowerShell 5.1이 네이티브 명령의 stderr 줄을 오류로 바꿔 종료 코드를 읽기 전에 끝낼 수 있다.
- `.env`는 `core.settings.load_env()`로만 읽는다(`dotenv` import 금지).

## 늘 지켜야 할 것

- 공통 장치. 값과 등록 순서를 그대로 둔다.
  - `FastAPI(title='Research Desk', docs_url=None, redoc_url=None)`. `/openapi.json`은 켜 둔다. 화면은 쓰지 않지만 이 PC 안에서만 열리거나 로그인 뒤에만 열리는 서버라 그대로 둔다. `/docs`·`/redoc`은 404다. `version`은 넘기지 않는다(`info`가 `{"title": "Research Desk", "version": "0.1.0"}`로 고정돼 있다).
  - 허용 호스트는 `127.0.0.1`, `localhost`, `testserver`이고 포트는 보지 않는다. 그 밖은 400 `Invalid host header`. `testserver`는 테스트 클라이언트의 호스트라 빼지 않는다. 호스트 검사는 `HostCheck`다: Starlette `TrustedHostMiddleware`와 같은 답(정확히 같은 이름만, 대소문자 구분, `*`·`www.` 넘기기 없음)을 내면서 대괄호 IPv6 호스트(`[::1]:8520` → `[::1]`)도 읽는다 — `TrustedHostMiddleware`는 첫 콜론에서 잘라 `[::1]`을 절대 들일 수 없다. `test_host_check.py`가 둘을 나란히 돌려 같은 답인지 본다. 일부러 다른 답이 둘 있다: `Host` 머리글이 둘 이상이거나, 포트가 1~65535의 숫자가 아니면(`127.0.0.1:abc`, `127.0.0.1:@evil.com`, `localhost:`) 400이다. `TrustedHostMiddleware`는 첫 머리글의 첫 콜론 앞만 보고 들였고, 그러면 `GET /assets`의 307 넘기기가 `Host` 머리글로 주소를 만들어 `http://127.0.0.1:@evil.com/assets/`(evil.com의 페이지)로 보냈다. 브라우저는 이런 머리글을 보내지 않으므로 인자 없는 `create_app()`에도 같은 검사를 건다 — 브라우저 요청의 답은 예전 그대로다(`test_app.py`가 그대로 통과).
  - `web` 명령은 이 목록에 `[::1]`과 `WEB_ALLOWED_HOSTS`를 더하고, 자기 페이지 출처를 실제 포트의 `127.0.0.1`·`localhost`·`[::1]`과 개발용 5173 둘로 넘긴다(`create_app(allowed_hosts=…, own_origins=…)`). 5173은 로그인(`WEB_AUTH_USERS`)이 없을 때만 넘긴다 — 이 PC의 개발자 화면이라 바깥에 여는 배포에서 쓰기를 열어 둘 까닭이 없다. 인자 없는 `create_app()`은 위의 예전 목록 그대로다.
  - GET·HEAD·OPTIONS가 아닌 요청에 `Origin`이 있고 그 출처가 `127.0.0.1:8520`, `localhost:8520`, `127.0.0.1:5173`, `localhost:5173`(각각 `http://`나 `https://`)이 아니면 403 `{"detail": "허용되지 않은 요청입니다."}`. `Origin`이 없으면 통과하고 `null`은 거절한다. 빈 `Origin:` 머리글과 출처로 읽히지 않는 값(`http://[`처럼 파이썬 주소 해석기가 예외를 내는 것 포함)도 다른 출처라 403이다 — 예외로 503과 트레이스백을 내지 않는다. 5173은 개발용 화면 서버(Vite)가 `/api`를 8520으로 넘기는 경우다.
  - `create_app(added_origins=…)`로 더한 출처(`WEB_ALLOWED_ORIGINS`)는 위 목록과 달리 스킴·호스트·포트를 모두 비교한다(`access.origin_key`: 대소문자와 기본 포트 http 80·https 443은 따지지 않는다). `https://desk.example.com`만 더했으면 `https://desk.example.com:443`은 되고 `http://desk.example.com`(같은 호스트의 암호화 안 된 쪽)·다른 포트·다른 호스트는 403이다. 이 PC의 페이지 목록(`own_origins`, `호스트:포트`)도 같은 열쇠로 비교한다(`own_origin_keys`: 각 항목을 `http`와 `https` 둘로 — 예전 호스트:포트 비교가 둘 다 들였으므로 기존 테스트가 그대로 통과한다). 그래서 `WEB_PORT=80`이면 브라우저가 보내는 `http://localhost`(기본 포트를 빼고 보낸다)가 자기 페이지이고, `ftp://127.0.0.1:8520`·`javascript://127.0.0.1:8520/…`·경로가 붙은 값은 어느 것과도 맞지 않는다(예전 `netloc` 비교는 이것들을 들였다).
  - 호스트 검사를 먼저 등록하고 출처 검사를 나중에 등록한다. 나중에 등록한 미들웨어가 바깥에서 먼저 돌므로 출처 검사가 먼저 판정한다(다른 호스트 + 다른 출처 = 403, 다른 호스트 + 자기 출처 = 400). 순서를 바꾸지 않는다.
  - CORS 장치를 더하지 않는다. API 주소의 HEAD·OPTIONS가 405인 것까지 테스트가 고정한다.
- 로그인(`users`가 비어 있지 않을 때만. 없으면 앱은 `create_app()`과 똑같다)
  - `BasicLogin`은 맨 마지막에 더해 가장 바깥에서 먼저 돈다. 자격이 없으면 출처·호스트 검사보다 먼저 401이고, 자격이 맞은 뒤에야 위의 403·400이 나온다. 순수 ASGI라 PDF 응답을 그대로 흘려보낸다.
  - 다른 사이트의 요청 거절: 브라우저가 `Sec-Fetch-Site: cross-site`나 `same-site`(형제 하위 도메인, 같은 호스트의 다른 포트 — 다른 출처지만 같은 사이트)를 붙인 요청은 최상위 이동(GET이고 `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest`가 `document`이거나 없음 — 다른 사이트의 링크를 눌러 들어온 경우)만 빼고 로그인을 보기도 전에 403 `{"detail": "허용되지 않은 요청입니다."}`다. 브라우저는 저장한 Basic 로그인을 다른 사이트 페이지의 그림·iframe·스크립트·fetch·폼 요청에도 붙이므로, 이것이 없으면 다른 사이트가 그림 태그 수천 개로 PDF를 하나씩 받게(원격 보관소에서 캐시로 내려받게) 할 수 있다. `same-origin`·`none`이나 머리글이 없는 요청은 로그인이 판정한다. 로그인이 없으면 이 검사도 없다.
  - 다른 사이트의 틀 금지: 로그인이 켜져 있으면 모든 답(열린 `GET /api/health`, 로그인의 401·403·503, 호스트 400, 404 포함)에 `X-Frame-Options: SAMEORIGIN`과 `Content-Security-Policy: frame-ancestors 'self'`를 한 번씩 붙인다(`FRAME_HEADERS`, `BasicLogin`의 `_framed`). 다른 사이트가 이 화면을 투명한 틀(iframe)에 넣고 쓰기 단추를 누르게 속이지 못하게 하는 장치다. Starlette는 예상 못 한 오류의 503을 모든 미들웨어 바깥(`ServerErrorMiddleware`)에서 보내므로, 로그인이 있으면 그 처리기도 머리글을 붙이는 `framed_unexpected_error`로 등록한다. 비교 화면의 PDF 틀(`frontend/src/main.jsx`의 `<iframe>`)은 같은 출처라 그대로 보인다. 로그인이 없으면 어느 답에도 붙이지 않는다(예전 답 그대로).
  - `GET /api/health`(메서드가 GET이고 경로가 정확히 이것)만 로그인 없이 연다(다른 사이트 요청 거절도 걸지 않는다). 같은 경로의 다른 메서드(POST·HEAD·OPTIONS…)는 다른 주소처럼 로그인을 거친다 — 아니면 로그인 없는 요청이 출처·호스트 검사까지 닿는다. `BasicLogin`이 유일한 문이다: 그대로 넘기는 것은 lifespan(시작·종료)과 `GET /api/health`뿐이고, 웹소켓은 받아들이기 전에 닫음 코드 1008로 닫는다(서버는 연결 요청에 403). 웹소켓 주소는 없고, 생기더라도 로그인 없이 열리면 안 되기 때문이다. 로그인이 없으면 웹소켓도 건드리지 않는다. 화면(`/`), `/assets`, `/openapi.json`을 포함한 나머지 모든 주소는 맞는 이름·비밀번호가 없으면 401 `{"detail": "인증이 필요합니다."}` + `WWW-Authenticate: Basic realm="Research Desk", charset="UTF-8"`이다. 본문이 JSON이라 화면의 `api()`가 그대로 오류 문장으로 보인다.
  - 항목 모양: `이름:scrypt.16384.8.1.<소금 32자리 16진수>.<키 64자리 16진수>`. 이름은 `[A-Za-z0-9._-]{1,32}`(대소문자 구분). 해시에 `$`가 없어 PowerShell·셸이 값을 바꾸지 않는다. 매개변수(n=16384, r=8, p=1, 키 32바이트, `maxmem` 64 MiB)는 고정이고 다른 값은 받지 않는다. 평문 비밀번호는 어디에도 두지 않는다.
  - scrypt 확인(`access.verify`, 한 번에 수십 밀리초·16 MiB)은 이벤트 루프가 아니라 로그인만 쓰는 스레드 `LOGIN_SLOTS`(4)개(`ThreadPoolExecutor`, 이름 `research-desk-login…`)에서 돈다. 이벤트 루프의 기본 작업 스레드(`asyncio.to_thread`, 기능들도 쓴다)를 쓰지 않는다. 확인 하나는 스레드에 넘긴 때부터 그 스레드가 끝낼 때까지 센다 — 요청이 끝날 때가 아니다. 브라우저가 요청을 그만둬도 이미 시작한 scrypt는 멈출 수 없으므로, 요청 기준으로 세면 그만둔 요청 자리마다 다섯 번째·여섯 번째 확인이 시작된다(검토에서 12개가 동시에 돈 것을 확인). 스레드를 기다리던 확인은 요청을 그만두면 버린다. 세는 확인이 `LOGIN_SLOTS + LOGIN_WAITING`(4 + 16)개면 그다음 요청은 확인도 기다림도 없이 바로 503 `{"detail": "로그인 확인이 밀려 있습니다. 잠시 뒤 다시 시도해 주세요."}`(`Retry-After: 1`)이다 — 끝없이 줄 세우면 마구 맞혀 보는 요청 수십 개 뒤에 진짜 사용자가 갇힌다. 기억한 로그인은 확인이 없으므로 이때도 통과한다. 스레드는 앱이 멈출 때(lifespan 종료) 닫고(`close()`), 다음 확인 때 새로 만든다. 모르는 이름도 무작위 해시로 똑같이 확인한다(걸리는 시간으로 이름이 있는지 알 수 없게). 틀린 비밀번호·모르는 이름은 `FAILED_LOGIN_DELAY_S`(1초)를 기다린 뒤 401이다. 머리글이 아예 없거나(브라우저의 첫 요청) Basic 자격으로 읽히지 않으면(다른 방식, 깨진 base64, 콜론 없음, UTF-8 아님) 기다리지도 확인하지도 않고 바로 401이다 — 비밀번호를 맞혀 본 것이 아니므로 기다릴 까닭이 없고, 기다리게 하면 값싼 머리글 하나로 연결을 1초씩 붙잡게 된다. 읽기 전에 크기를 먼저 본다: `Authorization` 머리글이 `access.MAX_AUTHORIZATION_BYTES`(4096바이트)를 넘거나 비밀번호가 `access.MAX_PASSWORD_BYTES`(UTF-8 1024바이트)를 넘으면 base64 풀기·HMAC·scrypt 전에 Basic 자격이 아닌 것으로 본다(서버 파서는 수 MB 머리글도 받는다).
  - 맞은 로그인은 프로세스 메모리에 최대 `LOGIN_CACHE_SIZE`(64)개 기억해 요청마다 scrypt를 돌리지 않는다. 열쇠는 머리글 원문이 아니라 프로세스마다 새로 만든 비밀로 계산한 `이름\0비밀번호`의 HMAC이다(같은 자격을 다르게 쓴 머리글도 한 칸, 메모리에 비밀번호가 남지 않음). 가득 차면 가장 오래 안 쓴 것부터 잊는다. 사용자를 바꾸려면 `.env`를 고치고 서버를 다시 켠다.
  - 기록: 로그인한 사용자의 GET·HEAD·OPTIONS가 아닌 요청마다 `research_desk.web.audit` 로거에 `웹 쓰기 요청: <이름> <메서드> <경로>` 한 줄(경로의 제어 문자는 `?`), 틀린 비밀번호·모르는 이름마다 `웹 로그인 실패: <이름> (<접속 주소>)` 한 줄(이름 모양이 아니면 `?`, 접속 주소의 제어 문자도 `?`). 접속 주소는 실제로 연결한 쪽이다 — `serve()`가 `proxy_headers=False`로 켜므로 `X-Forwarded-For`가 대신하지 못한다. 비밀번호와 머리글은 남기지 않는다. `research_desk.web.app` 로거와 따로라서 기능 사용 불가 경고 한 줄 규칙과 섞이지 않는다.
- 오류 응답
  - `NotReady` → 503 `{"detail": "<기능 이름> 기능을 지금 쓸 수 없습니다: <이유>"}`(`str(exc)`). 로컬 로그에는 `<메서드> <경로>: <문장>` 경고 한 줄만 남기고 트레이스백은 남기지 않는다. 그 기능 주소만 멈추고, 다른 기능과 `/api/health`는 200이다. 동기 핸들러, 비동기 핸들러, 의존 함수 어디서 나도 같다.
  - 그 밖의 예기치 못한 예외 → 트레이스백과 함께 로그(`logger.exception`)에 남기고 503 `{"detail": "데이터를 불러오거나 분석하지 못했습니다. 연결 상태를 확인하고 다시 시도해 주세요."}`. 예외 문장은 경로·키를 담을 수 있으므로 응답에 넣지 않는다.
  - 기능이 낸 `HTTPException`(404·409·422)은 FastAPI 기본 처리 그대로 `{"detail": …}`다.
- `GET /api/health` → `{"status": "ok"}`. 아무것도 확인하지 않는다. DB나 종목표 확인을 넣으면 "어떤 기능이 고장 나도 늘 200"이 깨진다.
- `FEATURES`에는 웹 주소가 있는 기능의 창구만 넣고, 목록 순서대로 `include_router(feature_router(feature))`한다. 주소가 없는 `analysis`·`prices`는 넣지 않는다. 목록 순서가 곧 주소 등록 순서이고 테스트가 고정하므로, 새 기능은 끝에 더한다. 앱의 주소 표(메서드·경로)는 정해진 목록과 정확히 같아야 하고, 같은 주소가 두 번 붙으면 안 된다.
- `feature_router`는 `web_router`를 먼저 본다. 명령이 있는 기능(peers, flows)은 창구가 FastAPI를 불러오지 않도록 라우터를 묶지 않고 `web_router()`로 넘긴다. 그런데 `web_router()`를 한 번 부르면 `peers.router`가 라우터가 아니라 하위 모듈이 되므로, 순서를 뒤집어 `feature.router`를 먼저 보면 모듈을 라우터로 넘기게 된다. 기능별로 `include_router(peers.router)` 같은 줄을 따로 쓰지 않는다.
- 화면 파일
  - 기본 위치 `DEFAULT_DIST`는 이 파일 위치에서 계산한 `<저장소>/frontend/dist` 절대 경로다. 현재 폴더 기준이 아니다.
  - 앱을 만들 때 `dist` 폴더가 있으면 `/assets`에 `dist/assets`를 연결한다. `dist`는 있는데 `dist/assets`가 없으면 Starlette `StaticFiles`가 RuntimeError를 내 앱 생성, 곧 서버 시작이 실패한다. 화면을 다시 빌드하면 풀린다.
  - `GET /`는 요청마다 `dist/index.html`을 찾아 `Cache-Control: no-cache`로 낸다. 그래서 다시 빌드하면 서버를 다시 켜지 않아도 새 화면이 나간다. 없으면 503 `{"detail": "프론트엔드를 먼저 빌드해 주세요: cd frontend && npm run build"}`.
  - 화면 라우트(`/assets`, `/`)는 기능 라우터 뒤에 붙는다.
- `health`, `index` 함수의 이름을 바꾸거나 docstring을 달지 않는다. `/openapi.json`의 `summary`·`operationId`(`health_api_health_get`, `index__get`)가 테스트로 고정돼 있다.
- 앱을 만들 때 설정을 읽지 않고(`load_env` 호출 없음) 어떤 기능 서비스도 만들지 않는다. 모듈을 import해도 앱이 생기지 않는다. 모듈 전역에 `app = create_app()`을 두지 않는다.
- `web` 명령
  - 시작할 때 `settings.load_env()`를 부르고(모든 명령의 공통 규칙, 기능은 준비할 때마다 또 읽는다), 그다음 웹 설정을 읽는다(`settings.read()`). 웹 설정이 없으면 예전 그대로 `Research Desk: http://127.0.0.1:8520/?view=<view>` 한 줄을 찍고 `uvicorn.run(<앱>, host='127.0.0.1', port=8520, proxy_headers=False)`. `uvicorn.run`에는 `host`·`port`와 `proxy_headers=False` 세 인자만 넘긴다(테스트가 고정). `proxy_headers`를 끄지 않으면 uvicorn이 127.0.0.1에서 온 연결의 `X-Forwarded-For`를 접속 주소로 믿는다 — 이 PC의 터널·프록시를 거치면 누구나 로그인 실패 줄의 주소를 마음대로 적을 수 있다. 서버가 멈추면 0이다. `--view`는 `reports`(기본)·`market`·`review`이고 그 밖은 사용법 오류 2다. 보기 이름은 화면 주소의 `?view=`에만 쓰이고 서버 동작은 같다.
  - 찍는 주소는 실제 주소다: `WEB_HOST`(IPv6는 대괄호)와 `WEB_PORT`. 모든 주소에 묶을 때(`0.0.0.0`, `::`)는 이 PC에서 열 수 있는 `127.0.0.1`·`[::1]`을 찍는다.
  - 닫힌 채 시작(fail-closed): `WEB_AUTH_USERS`가 없는데 `WEB_HOST`가 루프백(`127.0.0.1`·`localhost`·`::1`)이 아니거나, `WEB_ALLOWED_HOSTS`나 `WEB_ALLOWED_ORIGINS`가 하나라도 있으면 서버를 켜지 않는다 — stderr에 `웹 서버를 켜지 않았습니다. 이유: …` 한 줄, 종료 코드 4, uvicorn과 앱을 불러오기 전. 터널·프록시를 루프백 서버 앞에 두는 경우도 더한 호스트로 들어오므로 바깥으로 친다. 로그인 없이는 이 PC 안에서만 연다는 예전 규칙이 이렇게 지켜진다 — 이 조건을 느슨하게 하지 않는다.
  - 모든 항목을 켤 때 검사한다: `WEB_AUTH_USERS`의 항목마다(`access.parse_users`: 모양·이름·매개변수·같은 이름 두 번), 호스트마다(이름이나 IP 하나, IPv6는 대괄호 안, 소문자로 바꿔 비교), 출처마다(`https://호스트[:포트]`), `*`(모든 호스트·출처 허용)와 쉼표 사이 빈 항목은 거절. 이유는 변수 이름과 몇 번째 항목인지를 말하고 해시는 보이지 않는다. 모두 4다. `WEB_HOST`는 IPv6에 대괄호를 쓰지 않는다. `WEB_PORT`가 1~65535의 정수가 아니면 다른 숫자 설정처럼 `ValueError`(종료 코드 1)다. 빈 값은 없는 것으로 본다.
  - 로그인이 켜지면 stderr에 그 사실과 "다른 기기에서는 HTTPS로만"이라는 한 줄을 찍고, 기록 로거(`research_desk.web.audit`)에 시각이 붙는 stderr 출력을 한 번만 단다(루트 로거에는 출력이 없어 INFO 줄이 버려지기 때문). 루프백이 아닌 곳에 묶으면, 그리고 이 PC가 아닌 `http://` 출처를 더했으면 각각 stderr에 주의 한 줄을 찍는다. 이 줄들은 서버를 멈추지 않는다.
  - 프로세스 하나로 돈다. `workers`·`reload`를 넣지 않는다. 검토 되돌리기 기록, 커버리지 캐시, 웹 서버 AI 동시 호출 2개 제한, 분석 중 표시, 로그인 기억과 scrypt 동시 4개 제한이 모두 프로세스 메모리에 있다.
  - `web --hash-password <이름>`: 서버를 켜지 않는다. `serve()`가 맨 먼저 이것을 보고, `.env`를 읽기 전·uvicorn과 `.app`을 불러오기 전에 끝낸다(`access`는 표준 라이브러리만 쓴다). 이름 형식은 argparse `type=`이 보아 틀리면 사용법 오류 2. 비밀번호는 터미널이면 `getpass`로 두 번(화면에 안 보임), 터미널이 아니면(파이프, Git Bash의 mintty) 경고 한 줄 뒤 입력에서 두 줄을 읽는다 — 그래서 새 프로세스 테스트가 입력으로 비밀번호를 넣을 수 있다. 12자 미만이나 UTF-8 1024바이트 초과(둘 다 두 번째를 묻기 전에 — 로그인이 1024바이트 넘는 비밀번호를 읽지 않으므로 그런 항목은 로그인할 수 없다)·두 번이 다름·읽을 입력 없음은 stderr 한 줄과 1, stdout 비움. 성공하면 stdout에 `<이름>:<해시>` 한 줄만(여러 명이면 사람이 쉼표로 잇는다 — `WEB_AUTH_USERS=` 줄 전체를 찍으면 두 번째 사람의 줄이 첫 사람을 덮어쓰기 쉬워서다), stderr에 잇는 법 안내, 0.
  - 저장소 루트에서 실행한다. PDF 폴더(`./reports`)와 종목표 기본 경로가 현재 폴더 기준이다.
- FastAPI는 `web` 명령이 돌 때만 불러온다.
  - `cli.py`는 어느 명령이든 `research_desk.web.server`를 import한다. 그래서 `server.py` 최상위는 표준 라이브러리(`argparse`·`getpass`·`sys`)와 `core.settings`만 import하고, `.access`는 쓰는 함수 안에서, `uvicorn`과 `.app`(FastAPI와 모든 기능)은 `serve()` 안에서 import한다. `web/__init__.py`는 아무것도 import하지 않는다.
  - 이유: FastAPI·uvicorn은 `requirements-workspace.txt`에만 있다. `collect`·`tag`·`stocks`·`prices`·`flows`·`peers inspect`는 웹 패키지 없이 돌고 가볍게 시작해야 한다. `research_desk/tests/test_cli.py`가 새 프로세스로 `python -m research_desk`를 돌려 `fastapi`·`uvicorn`·`research_desk.web.app`(과 LangGraph·pymongo·유사 기업 웹 쪽·수급 웹 쪽)이 불러와지지 않았는지 확인한다.
  - 예외: `peers build`는 실행 중에 리포트 기능 창구를 거쳐 FastAPI를 불러오므로, `web`처럼 웹 패키지가 설치돼 있어야 돈다. 명령 없는 실행과 다른 명령은 그대로 웹 패키지에 기대지 않는다.

## 이 칸의 방식

- 새 기능 등록은 `app.py`의 `from research_desk.features import …` 줄과 `FEATURES` 목록에 창구 이름을 더하는 것으로 끝난다(라우터를 `router`로 묶은 창구든 `web_router()`를 둔 창구든 같다). 다른 연결 코드는 쓰지 않는다. 새 주소는 `/api/`로 시작하고 기존 주소와 겹치지 않아야 한다.
- 앱을 만들 때(`create_app`) `web_router()`가 불리므로 그 기능의 라우터·서비스 모듈과 FastAPI가 이때 올라온다. 서비스 객체를 만들거나 설정을 읽지는 않는다(그 기능의 `get_service`가 처음 요청 때 만든다).
- 기능 서비스는 각 기능의 `get_service`(라우터의 의존 함수)로 들어온다. web이 서비스를 만들거나 끼우지 않는다.
- 미들웨어·오류 처리기·`/api/health`·화면 라우트는 모두 `create_app()` 안에서 등록한다. 앱은 부를 때마다 새로 만들어진다.

## 테스트

- 실행: 저장소 루트에서 `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider research_desk/web`.
- `tests/conftest.py`의 `clean_env`(autouse)가 기능이 읽을 수 있는 변수를 모두 지우고, 현재 폴더와 홈 폴더(`USERPROFILE`·`HOME`)를 임시 폴더로 바꾸고, `core.db.supabase_client`를 거부하게 하고, 기능의 프로세스 전역 상태(`FEATURE_SERVICES`의 `_service`, analysis의 `_supabase_client`·`_analyzing`)를 새로 시작한다. 프로세스 전역 상태를 가진 기능을 더하면 `FEATURE_SERVICES`에 그 모듈을 더한다.
- 앱은 늘 `create_app(dist=<임시 폴더>)`로 만든다(`dist` fixture: `index.html`과 `assets/app.js`). 기본 폴더를 쓰는 경로는 `monkeypatch.setattr(app_module, 'DEFAULT_DIST', …)`로 돌린다. 실제 `frontend/dist`가 있든 없든 결과가 같아야 한다. `web` 명령 테스트는 `uvicorn.run`을 바꿔 끼워 서버를 띄우지 않는다. `test_start_workspace_script.py`는 `-SkipBuild -Python <가짜 .cmd>`로 스크립트를 돌린다(npm도 진짜 파이썬도 돌지 않는다). PowerShell을 띄우기 전에 스크립트가 `-Python`과 `[CmdletBinding()]`을 갖췄는지 보고 아니면 실행 없이 실패한다 — 그렇지 않은 스크립트는 진짜 서버를 띄우고, 그 서버가 파이프를 붙잡아 테스트가 끝나지 않는다(실제로 겪었다). 실행 환경도 `WEB_HOST=0.0.0.0`·빈 `WEB_AUTH_USERS`라 진짜 `web`에 닿아도 4로 바로 거절한다.
- 기능의 답이 필요하면 `app.dependency_overrides[<기능의 service 모듈>.get_service]`에 `fakes.py`의 가짜를 끼운다. compare는 의존 함수 없이 `reports.get_report` 창구를 거치므로 `reports_service._service`를 바꾼다. 테스트는 구조 검사에서 빠지므로 기능 하위 모듈을 import해도 된다.
- 예기치 못한 예외의 503을 보려면 `TestClient(app, raise_server_exceptions=False)`로 만든다. 기본값이면 예외가 테스트 안으로 다시 올라온다.
- 주소 표는 `fakes.py`의 `SPEC_ROUTES`와 `test_app.py`의 순서 목록으로 고정돼 있다. HEAD는 Starlette가 `/openapi.json` 옆에 붙이는 것 하나뿐이다. 새 기능의 주소는 거기에 더하고 기존 항목은 바꾸지 않는다. 새 요청 본문 모델은 `/openapi.json` 스키마 이름 목록에 더한다(`PeerSearchBody`처럼). `feature_router`는 `web_router`만 있는 창구, `router`만 있는 창구, 둘 다 있는 창구(`web_router`가 이긴다), 실제 기능 창구들로 시험한다.
- `test_isolation.py`는 실제 기능 서비스로, DB 설정이 없을 때와 종목표가 없을 때 멈추는 기능과 멈추지 않는 기능, 원인을 고친 뒤 재시작 없는 회복, 응답에 경로가 없음을 본다. 새 기능은 자기 준비 조건을 여기에 더한다(유사 기업은 공개 빌드 없음과 검색의 `OPENAI_API_KEY` 없음까지, 상태 줄은 주가 창구의 `주가` 503).
- 꼭 지킬 검증: 허용 출처 넷과 쓰기 메서드(POST·PUT·PATCH·DELETE), 다른 호스트 400, 두 검사의 순서, `NotReady` 503(동기·비동기 핸들러·의존 함수)과 경고 한 줄, 일반 503과 트레이스백 로그와 비밀 미노출, health는 늘 200, 화면 파일·`no-cache`·빌드 안내 503·`index.html`을 요청마다 찾음, 기본 화면 폴더, `/openapi.json` 켜짐·docs 꺼짐, 앱을 만들 때 설정을 읽지 않음.
- 웹 설정과 시작: `test_web_settings.py`가 기본값, 실제 포트를 따르는 자기 페이지, 닫힌 채 시작의 조합마다(루프백 아닌 묶기, 루프백 + 더한 호스트, 루프백 + 더한 출처) 사용자 없이는 4·있으면 로그인과 함께 시작, 잘못된·겹친·약한 매개변수 항목과 `*`·빈 항목·틀린 모양 거절, 빈 값, 틀린 포트의 `ValueError`, `.env`에서 읽기, 찍는 주소와 uvicorn 인자, 기록 줄의 stderr 출력(한 번만)을 본다. 이 테스트는 기록 로거의 출력을 끝나고 되돌린다. `test_host_check.py`가 `HostCheck`와 `TrustedHostMiddleware`를 같은 머리글로 나란히 돌리고(일부러 다른 답인 포트 아닌 포트·머리글 둘은 따로 400을, `/assets` 넘기기가 다른 호스트로 가지 않는지도 본다), 인자 없는 `create_app()`이 `WEB_*` 값이 있어도 예전 앱인지 본다.
- 더한 출처: `test_added_origins.py`가 스킴까지 비교(https만 더하면 http는 403), 기본 포트 떼기, 자기 페이지는 예전 비교 그대로를 본다.
- 로그인: `test_access.py`가 항목 모양·확인·Basic 머리글·출처 열쇠를, `test_login.py`가 다른 사이트 요청 거절(그림·iframe·fetch·폼은 403, 최상위 이동은 로그인으로)과 `create_app(users=…)`로 만든 앱에서 401 모양과 머리글, health만 열림, 맞는·틀린 비밀번호, 모르는 이름도 scrypt를 탐, 기억 64개와 열쇠, 이벤트 루프 밖 로그인 전용 스레드·동시 4개(요청을 그만둬도 다섯 번째가 시작되지 않음)·기다림 16개를 넘으면 바로 503·앱이 멈추면 스레드도 멈춤, 검사 순서, 기록 줄을 본다. `httpx.ASGITransport`는 lifespan을 보내지 않으므로 비동기 시험은 `serving(app)`(시작·종료를 보내는 도우미)으로 앱을 돌린다 — 그래야 로그인 스레드가 시험 뒤에 남지 않는다. scrypt가 느리므로 진짜 해시는 모듈 범위 fixture에서 한 번만 만들고, 많은 사용자가 필요한 시험은 `access.verify`를 가짜로 바꾼다. 실패 대기는 `_pause_after_failure`를 바꿔 기록만 한다(시간을 재지 않는다).
- `web --hash-password`: `test_hash_password.py`가 터미널(가짜 `getpass`)과 터미널이 아닌 입력, 짧은·다른·없는 비밀번호, 이름 형식 오류 2, 출력 한 줄이 `parse_users`·`verify`로 되돌아가는지, `uvicorn.run`·`load_env`를 부르지 않는지를 보고, 새 프로세스(`-X importtime`, 입력으로 비밀번호 두 줄)에서 FastAPI·uvicorn·Starlette·`research_desk.web.app`이 올라오지 않는지 본다. 이 명령은 `.env`를 읽기 전에 끝나고 파일·네트워크에 닿지 않으므로 새 프로세스로 실제 실행해도 된다(다른 명령은 새 프로세스로 실행하지 않는다).
