# 바깥과의 약속

이 시스템의 소비자는 둘이다: 화면(`frontend/`, 브라우저)이 쓰는 **웹 API**, 그리고 운영자·`scripts/*.ps1`·윈도우 작업 스케줄러가 쓰는 **명령**. 아래 주소·요청 값·응답 키·상태 코드·문구는 화면과 스크립트가 그대로 의존한다. 바꾸려면 소비자 쪽을 같이 바꾼다.

## 웹 API — 공통 약속

- **접속.** 기본 `http://127.0.0.1:8520`, 로그인 없음(웹 설정 `WEB_HOST`·`WEB_PORT`로 바꾼다). `Host`는 `127.0.0.1`·`localhost`·`testserver`만 받는다 — 그 밖은 400. `web` 명령으로 켠 서버는 `[::1]`과 `WEB_ALLOWED_HOSTS`의 호스트도 받는다. `Host` 머리글은 정확히 하나여야 하고, 포트가 붙었다면 1~65535의 숫자여야 한다 — 아니면 400.
- **쓰기 요청의 출처.** GET·HEAD·OPTIONS가 아닌 요청에 `Origin`이 있고, 그 출처가 `127.0.0.1:8520`·`localhost:8520`·`127.0.0.1:5173`·`localhost:5173`의 `http://`·`https://` 페이지가 아니면(스킴·호스트·포트로 비교, 기본 포트 80·443은 적든 안 적든 같다) 403 `{"detail": "허용되지 않은 요청입니다."}`. 비어 있거나 출처로 읽히지 않는 `Origin`(`http://[` 등)도 같은 403이다. `Origin` 머리글이 아예 없으면 통과한다. `web` 명령으로 켠 서버에서는 8520 대신 실제 포트이고 `[::1]:<포트>`도 받으며, 로그인(`WEB_AUTH_USERS`)이 켜져 있으면 5173 둘은 받지 않고, `WEB_ALLOWED_ORIGINS`의 출처는 스킴·호스트·포트가 모두 맞아야 한다(기본 포트 http 80·https 443은 적든 안 적든 같다).
- **로그인(`WEB_AUTH_USERS`가 있을 때만).** `GET /api/health`를 뺀 모든 주소(화면 `/`, `/assets/*`, `/openapi.json` 포함)는 맞는 이름·비밀번호의 `Authorization: Basic …`이 없으면 401 `{"detail": "인증이 필요합니다."}`이고 머리글 `WWW-Authenticate: Basic realm="Research Desk", charset="UTF-8"`이 붙는다(브라우저가 로그인 창을 띄운다). 틀린 비밀번호·모르는 이름은 약 1초 뒤에 같은 401이다. `Authorization`이 Basic 자격이 아니거나(다른 방식, 깨진 값) 4096바이트를 넘거나 비밀번호가 UTF-8로 1024바이트를 넘으면 기다림 없이 바로 같은 401이다. 비밀번호 확인이 한꺼번에 몰려(4개가 돌고 16개가 기다리는 중) 더 받을 수 없으면 확인 없이 바로 503 `{"detail": "로그인 확인이 밀려 있습니다. 잠시 뒤 다시 시도해 주세요."}`(머리글 `Retry-After: 1`)이다 — 이미 로그인해 서버가 기억하는 사용자는 이때도 그대로 들어온다. 로그인 확인이 호스트(400)·출처(403) 검사보다 먼저다. 브라우저가 `Sec-Fetch-Site: cross-site`나 `same-site`로 표시한 요청은 최상위 이동(GET, `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest: document`이거나 없음)이 아니면 로그인과 상관없이 403 `{"detail": "허용되지 않은 요청입니다."}`다. 로그인이 켜져 있으면 모든 답(`GET /api/health`, 401·403·400·503 포함)에 머리글 `X-Frame-Options: SAMEORIGIN`과 `Content-Security-Policy: frame-ancestors 'self'`가 붙는다(다른 사이트의 틀 안에서는 열리지 않는다). `/api/health`도 GET이 아닌 메서드는 다른 주소처럼 로그인을 거친다. 웹소켓 연결은 받지 않는다(받아들이기 전에 닫음 코드 1008, 서버는 연결 요청에 403). 로그인이 꺼져 있으면 401도 이 403도 없다. 화면(`frontend/src/api.js`)은 401 본문의 `detail`을 다른 오류처럼 문장으로 보여 준다.
- **오류 모양.** 허용 호스트 거절(400)만 본문이 일반 글자 `Invalid host header`이고, 나머지 오류 응답 본문은 언제나 `{"detail": ...}`이다.
  - 업무 오류(404·409·422)는 `detail`이 아래 각 주소에 적은 고정 한국어 문장이다.
  - 요청 값 형식·범위 오류(정수가 아닌 id, 범위 밖 `days`, 정해진 값이 아닌 `unit`·`action` 등)는 422이고 `detail`은 FastAPI 기본 형식(오류 항목 목록)이다.
  - **기능 사용 불가:** 한 기능이 준비에 실패하면 그 기능의 주소만 503 `{"detail": "<기능 이름> 기능을 지금 쓸 수 없습니다: <이유>"}`. 기능 이름은 `기업 목록`, `리포트`, `분석`, `커버리지`, `검토`, `주가`, `유사 기업`, `수급` 중 하나다. 다른 기능의 공개 창구를 거쳐 전해진 실패는 실패한 기능의 이름으로 보인다(예: 커버리지 화면에서 `리포트 기능을 지금 쓸 수 없습니다: …`, 상태 줄 주소에서 `주가 기능을 지금 쓸 수 없습니다: …`). 비교 주소는 자기 이름을 쓰지 않는다 — 리포트를 못 읽으면 `리포트`, 모델 키·codex가 없으면 `분석` 이름으로 보인다. 이유에는 경로·키 값·오류 추적이 없다. 원인을 고치면 다음 요청에서 회복한다.
  - **예기치 못한 오류:** 503 `{"detail": "데이터를 불러오거나 분석하지 못했습니다. 연결 상태를 확인하고 다시 시도해 주세요."}`.
- **리포트 공개 모양**(여러 응답이 쓰는 리포트 객체): 키는 `id, title, file_name, published_at, publisher, report_type, stock_codes, company_names, sectors_major, sectors_minor, products, summary, pdf_url`. `pdf_url`은 `/api/reports/{id}/pdf`. `summary`는 그 리포트의 현재 버전(`llm-summary@1.0`) 분석 결과 객체(표의 모든 칸, 읽은 방식 `input_mode`: `text`|`page_image` 포함)이거나 `null`. `file_path`·저장 경로·키는 절대 들어가지 않는다.
- **종목 코드.** 주소의 `{code}`는 종목표 조회(기업 정보, 관심 기업 존재 확인)에서만 6자리가 되도록 앞을 0으로 채운다. DB 조회에는 받은 그대로 쓴다.
- **문서 화면.** `/docs`·`/redoc`은 꺼져 있다(404). `GET /openapi.json`은 자동 생성 API 설명을 준다.

## 웹 API — 주소별

### `GET /api/health`
→ 200 `{"status": "ok"}`. 어떤 기능이 고장 나도 항상 200. 로그인이 켜져 있어도 이름·비밀번호 없이 열린다(바깥 상태 확인용 — 다른 것은 답하지 않는다). 허용 호스트 검사는 그대로 받는다.

### `GET /api/workspace` (기업 목록)
→ `{"stocks": [{"code", "name", "sector_major", "sector_minor"}…], "favorites": ["코드"…]}`. `stocks`는 종목표 전체를 파일 순서대로, 빈 업종은 `""`. 오류: 종목표를 못 읽으면 503 기업 목록 사용 불가(이유 `종목표 파일을 읽을 수 없습니다`). 관심 기업 파일 경로(`FAVORITES_PATH`, 없으면 홈 폴더의 기본 파일)가 폴더면 같은 503(이유 `관심 기업 파일 경로(FAVORITES_PATH)가 파일이 아니라 폴더를 가리킵니다`) — 파일을 읽거나 쓰지 않는다.

### `PUT /api/favorites/{code}` 본문 `{"enabled": true|false}` (기업 목록)
→ `{"favorites": [...]}`(바뀐 뒤 전체 목록). 켜기는 중복 없이 끝에 더하고, 끄기는 없으면 그대로. 오류: 종목표에 없는 코드 404 `종목을 찾을 수 없습니다.`(끌 때도 같다), `enabled`가 없거나 참/거짓이 아니면 422. 종목표를 못 읽거나 관심 기업 파일 경로가 폴더면 위와 같은 503이 404보다 먼저다.

### `GET /api/stocks/{code}/reports` (리포트)
→ `{"stock": {"code", "name", "sector_major", "sector_minor"}, "reports": [리포트 공개 모양…]}`. 그 코드를 `stock_codes`에 담은 분석 대상 행 중 `published_at ≥ 2000-01-01`, `published_at` 내림차순 → `id` 내림차순. 오류: 종목표에 없는 종목 404 `종목을 찾을 수 없습니다.`

### `GET /api/reports/{rid}/pdf` (리포트)
→ `application/pdf`. 오류: 분석 대상 행이 아님 404 `기업 보고서를 찾을 수 없습니다.` / 저장 폴더 밖이거나 PDF가 아님 404 `PDF를 찾을 수 없습니다.` / 파일 없음(원격 PDF 보관소가 켜져 있으면 보관소에도 없음) 404 `로컬 PDF 파일이 없습니다. 수집 상태를 확인해 주세요.` / 보관소 설정이 틀림 503 `리포트 기능을 지금 쓸 수 없습니다: PDF 보관소 설정(STORAGE_REMOTE, STORAGE_S3_*)이 올바르지 않습니다` / 보관소에 닿지 못함은 예기치 못한 오류 503. 보관소가 꺼져 있으면(기본) 보관소 쪽 두 오류는 나지 않는다.

### `POST /api/reports/{rid}/analyze` (리포트 → 분석)
인자: `force`(참·거짓, 기본 거짓).
→ 리포트 공개 모양 + `"analysis_reused": true|false`(재무 상세가 있는 저장 결과를 그대로 돌려줬으면 true). 오류: 404 `기업 보고서를 찾을 수 없습니다.` / 409 `이 보고서는 분석 중입니다. 잠시 후 새로고침해 주세요.` / 422 `금융 정보 분석은 단일종목 보고서를 선택해 주세요.` / PDF 404 두 문구(위와 같음) / 원격 PDF 보관소 설정이 틀림 503 `분석 기능을 지금 쓸 수 없습니다: PDF 보관소 설정(STORAGE_REMOTE, STORAGE_S3_*)이 올바르지 않습니다`(보관소에 닿지 못함은 예기치 못한 오류 503, 둘 다 아무것도 저장하지 않음) / 422 `PDF에서 읽을 수 있는 텍스트가 없습니다.`(파일을 못 엶·0쪽·글자 분석의 첫 쪽이 한도 초과, 그리고 그림 분석인데 모델이 그림을 받지 못하거나 한 쪽도 그리지 못함) / 422 `그림으로도 리포트 내용을 읽지 못했습니다.`(그림 분석의 답이 비었음, 아무것도 저장하지 않음) / 모델 키·codex CLI가 없으면 503 `분석 기능을 지금 쓸 수 없습니다: <키 이름>가 설정되지 않았습니다. .env에 추가 후 분석 다시 시도하세요.` 또는 `…: codex CLI를 찾을 수 없습니다. 설치 후 \`codex login\`으로 로그인하세요.` 호출 한 번은 최대 `PHASE2_PER_REPORT_TIMEOUT_S`(180초)에 일시 오류 재시도 1회가 더해질 수 있다. 그림 분석(글자가 사실상 없는 PDF)은 호출 한 번 최대 `PHASE2_IMAGE_TIMEOUT_S`(360초)이고 시간 초과는 다시 시도하지 않는다(일반 503). 다른 일시 오류는 1회 더.
- `force`(질의 값, 기본 거짓): 참이면 저장 결과 재사용을 건너뛰고 새로 분석한다(다시 분석). 이때 `analysis_reused`는 늘 `false`다. 참·거짓이 아닌 값은 FastAPI 422. 나머지 순서·오류는 같고, 실패하면 기존 결과는 그대로다.
- 409는 같은 리포트를 분석·지우는 중이거나 그 리포트가 낀 비교 해석문을 만드는 중일 때다.
- 새 결과가 저장되면 이 리포트를 앞 문서로 삼은 다른 리포트의 비교 해석문이 비워진다.

### `DELETE /api/reports/{rid}/analysis` (리포트 → 분석)
→ 200 리포트 공개 모양(`summary: null`, `analysis_reused` 없음). 그 리포트의 분석 결과 행을 지우고(버전 무관), 이 리포트를 앞 문서로 삼은 다른 리포트의 비교 해석문도 비운다. 지울 결과가 없어도 같은 200이다. 리포트 종류와 상관없이 지운다. 모델 키·종목표가 필요 없다. 오류: 분석 대상 행이 아님 404 `기업 보고서를 찾을 수 없습니다.`(먼저) / 409 `이 보고서는 분석 중입니다. 잠시 후 새로고침해 주세요.` / DB 설정 없음 503 `리포트 기능을 지금 쓸 수 없습니다: DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다`(analysis 쪽 준비가 따로 실패하면 `분석 기능을 지금 쓸 수 없습니다: …`) / 그 밖은 일반 503. 쓰기 주소라 다른 출처는 403.


### `GET /api/compare?left=<id>&right=<id>` (비교)
→ `{"left": 리포트, "right": 리포트, "same_publisher": bool, "metrics": [...], "narrative": 문자열|null, "target_price_change": {...}|null}`. AI를 부르지 않는다.
- `left`는 앞 문서(`published_at`, 같으면 `id`가 작은 쪽), `right`는 뒷 문서다. 요청의 순서와 상관없다.
- `metrics` 항목: `metric, fiscal_period, unit, currency, accounting_basis, value_type, scenario, previous, current, delta, change_pct, change_label, previous_evidence, current_evidence`. `change_pct`는 %·0·음수가 끼면 `null`이고, 그때 `change_label`이 `+1.50%p`·`흑자 전환`·`적자 전환`·`음수→양수`·`양수→음수`·`… (증감률 미표시)` 중 하나다.
- `target_price_change`: 두 문서의 새 목표주가가 다 있을 때만 `{"delta", "change_pct", "change_label"}`, 아니면 `null`.
- `narrative`: 뒷 문서에 이 앞 문서와의 해석문이 저장돼 있을 때만 그 글, 아니면 `null`.
- 오류: 어느 쪽이든 분석 대상 리포트가 아니면 404 `기업 보고서를 찾을 수 없습니다.` / 422 `금융 비교는 단일종목 보고서 두 개를 선택해 주세요.` / `서로 다른 보고서 두 개를 선택해 주세요.` / `같은 기업의 보고서를 선택해 주세요.`

### `POST /api/compare/analyze` 본문 `{"left": id, "right": id}` (비교)
→ 위와 같은 모양에 `narrative`가 채워진다. 같은 짝의 해석문이 이미 저장돼 있으면 AI를 부르지 않고 그것을 돌려준다. 오류: 위 404·422 + 둘 중 하나라도 분석·지우는 중이거나 다른 해석문을 만드는 중이면 409 `선택한 보고서를 분석하거나 지우는 중입니다. 잠시 후 다시 시도해 주세요.` + 둘 중 분석 결과가 없으면 422 `선택한 두 보고서를 먼저 분석해 주세요.` + 모델 키·codex가 없으면 503 분석 사용 불가. 순서는 404·422(짝 규칙) → 409 → 422(분석 결과 없음) → 저장된 해석문 재사용 또는 AI. 해석문을 만드는 동안(AI 자리를 기다리는 동안 포함) 두 리포트의 분석·지우기는 409다.

### `GET /api/market` (커버리지)
인자: `days`(정수 1~36500, 기본 36500), `unit`(`D`|`W`|`M`, 기본 `W`), `level`(`sectors_major`|`sectors_minor`|`products`, 기본 `sectors_major`), `items`(여러 번 줄 수 있음, 기본 없음 = 전체), `include_oos`(참/거짓, 기본 false). 잘못된 값은 422.
→ `{"total", "inscope", "oos", "publishers", "latest", "earliest", "available_items", "coverage", "ranking", "types"}`
- `total`/`inscope`/`oos`: 기간 안 행 수(`include_oos`가 false면 `oos`는 0).
- `publishers`: 서로 다른 발행처 수. `latest`/`earliest`: 집계 날짜의 끝과 처음(`YYYY-MM-DD`, 없으면 `null`).
- `available_items`: 그 수준(`level`)에서 고를 수 있는 값 목록(가나다순).
- `coverage`: `[{"bucket": ISO 시각, "sector": 값, "count"}]`(분석 대상만). `ranking`: `[{"code", "count", "name"}]`(종목표에 없는 코드는 이름 `""`). `types`: `[{"bucket", "report_type", "count"}]`(`include_oos`면 분석 대상 외 포함).

### `GET /api/stocks/{code}/activity` (커버리지)
인자: `days`(1~36500, 기본 36500), `unit`(`D`|`W`|`M`, 기본 `W`). 잘못된 값은 422.
→ `{"timeline": [{"bucket", "count"}], "publishers": [{"publisher", "count"}], "total"}`. 그 코드를 `stock_codes`에 담은 분석 대상 행 전부를 리포트 종류와 상관없이 센다. `publishers`는 상위 5곳 + 나머지를 `기타` 한 줄로.

### `GET /api/review?skipped=<id>&skipped=<id>…` (검토)
→ `{"remaining": 남은 대기 수, "report": 다음 행 또는 null}`. `report`는 `review_needed` 행 중 `skipped`의 id를 뺀 것에서 `tagged_at`이 가장 오래된 행이다. `remaining`은 `skipped`와 상관없이 `review_needed` 행 전체의 정확한 개수다. `report`는 그 행의 모든 열에서 `file_path`만 빼고 `"pdf_url": "/api/review/{id}/pdf"`를 붙인 것이다(`file_hash_sha256` 등 나머지 열은 그대로 나간다).

### `GET /api/review/{rid}/pdf` (검토)
→ `application/pdf`. 오류: 행 없음 404 `검토할 보고서가 없습니다.` / PDF 경로 오류는 리포트 PDF와 같은 두 문구 / 원격 PDF 보관소 설정이 틀림 503 `검토 기능을 지금 쓸 수 없습니다: PDF 보관소 설정(STORAGE_REMOTE, STORAGE_S3_*)이 올바르지 않습니다` / 보관소에 닿지 못함은 예기치 못한 오류 503.

### `GET /api/review/{rid}/preview` (검토)
→ `{"page_count": 쪽 수, "preview_pages": min(3, page_count)}`. 오류는 위 PDF와 같다.

### `GET /api/review/{rid}/pages/{page}` (검토)
→ 그 쪽의 120dpi PNG, `Cache-Control: private, max-age=300`. 오류: `page`가 1~3 밖 404 `미리보기는 첫 3페이지까지 제공됩니다.` / 없는 쪽 404 `페이지가 없습니다.` / 행·PDF 오류는 위와 같다.

### `POST /api/review/{rid}/action` 본문 `{"action": "verify"|"oos"|"retag", "reason": 사유|null}` (검토)
→ `{"undo_token": 문자열, "report_id": id}`. 오류: 행 없음 404 `검토할 보고서가 없습니다.` / `oos`인데 사유 없음 422 `분석 대상 제외 사유를 선택해 주세요.` / `action`·`reason`이 정해진 값(`foreign`·`fund`·`digital`·`private`·`ir_self`)이 아님 422 / 대기 상태가 아님 409 `다른 작업에서 처리한 보고서입니다. 목록을 새로고침해 주세요.` / 읽은 뒤 상태가 바뀜 409 `보고서 상태가 바뀌었습니다. 새로고침해 주세요.`

### `POST /api/review/undo/{token}` (검토)
→ `{"report_id": id}`. 오류: 409 `되돌릴 작업이 없거나 서버가 재시작되었습니다.` / 409 `후속 작업이 처리한 보고서라 되돌릴 수 없습니다.` / 409 `후속 작업이 시작되어 되돌릴 수 없습니다.` / 행이 사라짐 404 `검토할 보고서가 없습니다.`

### `GET /api/stocks/{code}/peers?window=1w|1m|3m&segment=<번호>` (유사 기업)
인자: `code`는 `^[0-9A-Z]{6}$`만 받는다(앞에 0을 채우지 않는다 — `5930`은 422). `window`는 `1w`|`1m`|`3m`(기본 `1m`). `segment`는 0 이상 정수(기본: 시드 사업부문 중 매출 비중이 가장 큰 것, 비중 미상은 뒤).
확인 순서(앞에서 막히면 뒤는 없다): 형식 오류 422(FastAPI 기본 형식, 아무것도 준비하지 않음) → 준비 실패 503 → 공개된 유사도 계산 결과 없음 503 → 종목표에 없는 코드 404 `종목을 찾을 수 없습니다.` → 공개 빌드에 시드의 프로필이나 회사 임베딩이 없음 404 `이 종목은 유사 기업 자료가 없습니다.` → 시드에 없는 부문 번호 422 `그 사업부문이 없습니다.`
503 이유(`유사 기업 기능을 지금 쓸 수 없습니다: …`): `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다`, `종목표 파일을 읽을 수 없습니다`, `아직 공개된 유사도 계산 결과가 없습니다(python -m research_desk peers build)`. 리포트 수·주가를 읽다 난 준비 실패는 `리포트`·`주가` 이름 그대로 온다. 주가 표가 비어 있는 것은 실패가 아니다(`price: null`).
→
```
{"seed": {"code", "name", "market", "sector_minor",
          "profile": {"niche_industry", "summary", "keywords": [...],
                      "segments": [{"no", "name", "revenue_share_pct", "products": [...]}]},
          "is_holding", "is_financial", "info_quality", "coverage", "price"},
 "basis": {"fiscal_year", "build_id", "built_at", "companies_profiled", "companies_eligible"},
 "window", "segment": {"no", "name", "revenue_share_pct"} | null,
 "price_as_of", "seed_excess_pct", "judgeable",
 "peers": [{"rank", "code", "name", "market", "sector_minor", "one_line", "tier",
            "company_match": {"similarity", "percentile", "tier"} | null,
            "segment_match": {"segment", "revenue_share_pct", "similarity", "percentile", "tier"} | null,
            "segments": [{"no", "name", "revenue_share_pct"}],
            "shared_terms": [{"term", "companies"}],
            "same_industry", "is_holding", "is_financial", "info_quality",
            "coverage", "price", "reaction", "candidate", "not_candidate_reasons": [...]}]}
```
- `coverage` = `{"stock_reports", "sector_mentions", "other_research", "last_stock_report_date": "YYYY-MM-DD"|null, "brokers", "label": "none"|"few"|"covered"}`(최근 365일).
- `price` = `{"as_of", "close", "market_cap", "avg_value_20d", "traded", "returns": {"1w", "1m", "3m"}, "excess": {"1w", "1m", "3m"}, "flags": [...]}`, 그 종목 스냅샷이 없으면 `null`. 수익률·초과수익률은 % 실수(12.3 = +12.3%), 금액은 원 단위 정수, 모르는 값은 `null`. `flags`의 값은 `no_data`, `short_history`, `halted`, `admin_issue`.
- `tier`: `very_high`|`high`|`related`. `reaction`: `none`|`partial`|`reacted`|`undetermined`. `not_candidate_reasons`: `has_reports`, `reacted`, `undetermined`, `not_traded`, `low_liquidity`, `holding`, `weak_similarity` 중 해당하는 것을 이 순서로, 후보면 `[]`.
- `revenue_share_pct`가 -1이면 비중 미상. `one_line`은 틈새 업종, 없으면 요약(둘 다 없으면 `""`). `same_industry`는 종목표 `산업명(중)`이 같으면 true, 다르면 false, 한쪽이 비면 null. 피어의 `segments`는 그 피어의 사업부문 전체(매출 비중 순). `shared_terms`는 최대 5개.
- `segment`는 고른 시드 부문이고, 시드에 부문이 없으면 null이다(그때 모든 `segment_match`도 null).
- `price_as_of`는 시드 스냅샷의 기준일, `seed_excess_pct`는 고른 기간의 시드 초과수익률(%p)이고 없으면 각각 null. `judgeable`은 `seed_excess_pct`가 10 이상일 때만 true다. false면 모든 피어의 `reaction`이 `undetermined`이고, 화면은 `seed_excess_pct`가 있으면 `시드가 시장보다 10%p 이상 오르지 않아 반응을 판정하지 않습니다`를, null이면 `기준 회사의 주가 자료가 없어 반응을 판정하지 않습니다`를 보여 준다.
- `basis`: 응답에 쓴 공개 빌드. `built_at`은 그 빌드의 끝 시각, `companies_eligible`·`companies_profiled`는 그 빌드의 대상·성공 회사 수.
- `peers`는 순위 순 최대 50개이고 비어 있을 수 있다. 새 빌드가 공개되면 서버를 다시 켜지 않아도 다음 요청부터 그 빌드를 쓴다.
- AI를 부르지 않는다.

### `POST /api/peers/search` 본문 `{"q": 문자열, "window": "1w"|"1m"|"3m", "limit": 정수}` (유사 기업)
- `q`는 앞뒤 공백을 뺀 뒤 2~100자(필수). `window` 기본 `1m`. `limit`은 JSON 정수 1~50(기본 30, `"30"` 같은 글자나 소수는 422). 어기면 아무것도 준비하지 않고 422(FastAPI 기본 형식).
- AI(질의 임베딩)를 부르는 주소라 POST다. 다른 출처의 쓰기 거절이 그대로 걸린다.
→ `{"query": 앞뒤 공백을 뺀 q, "basis": 위와 같음, "window", "price_as_of": 결과들의 주가 기준일 중 가장 늦은 것|null, "results": [{"rank", "code", "name", "market", "sector_minor", "one_line", "matched_terms": [표기…], "segment_match": {"segment", "revenue_share_pct"}|null, "coverage", "price"}]}`. 결과는 최대 `limit`개이고 `coverage`·`price`는 위와 같은 모양이다. 시드가 없으므로 `reaction`·`candidate`가 없다. `matched_terms`는 질의 용어와 완전히 일치한 그 회사의 용어(빌드 용어표의 표기, 없으면 질의에 쓴 표기), `segment_match`는 그 회사의 가장 가까운 사업부문(부문 순위에 든 회사만, 아니면 null).
- 오류: 위의 503 세 이유, 그리고 이 주소만 `유사 기업 기능을 지금 쓸 수 없습니다: OPENAI_API_KEY가 설정되지 않았습니다`(같은 질의가 서버 캐시에 있으면 키 없이도 답한다). 임베딩 호출의 시간 초과(15초)·거부는 예기치 못한 오류의 503 문장이다.

### `GET /api/flows?investor=<키>&min_cap=<억 원>&date=YYYY-MM-DD&sort=score|rank|pct|amount&limit=<n>` (수급)
인자(형식·범위가 틀리면 아무것도 준비하지 않고 422, FastAPI 기본 형식): `investor`는 주체 키 11개(`pe_fund`, `foreigner`, `institution`, `pension`, `trust`, `fin_invest`, `insurance`, `bank`, `other_fin`, `other_corp`, `individual`) 중 하나(기본 `pe_fund`). `min_cap`은 억 원 단위 정수 0~10,000,000(기본 1000). `date`는 `YYYY-MM-DD`로 쓴 실제 날짜(기본: 순위를 매긴 가장 최근 날. 시각이 붙었거나 숫자만 쓰면 422). `sort`는 `score`|`rank`|`pct`|`amount`(기본 `score`). `limit`은 정수 1~200(기본 50).
확인 순서(앞에서 막히면 뒤는 없다): 형식 오류 422 → 준비 실패 503 → 순위를 매긴 날이 없음 503 → `date`가 순위를 매긴 날 목록에 없음 404 `그날의 수급 순위가 없습니다.`
503 이유(`수급 기능을 지금 쓸 수 없습니다: …`): `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다`, `종목표 파일을 읽을 수 없습니다`, `아직 순위를 매긴 날이 없습니다(python -m research_desk flows update)`(요청마다 다시 확인하고 기억하지 않는다). 리포트 수를 읽다 난 준비 실패는 `리포트` 이름 그대로 온다.
→
```
{"date": "YYYY-MM-DD", "dates": ["YYYY-MM-DD", …], "investor", "min_cap", "sort", "total",
 "rows": [{"no", "code", "name", "market", "market_cap", "amount", "pct", "rank", "window_days",
           "short_history", "score", "ref_ranks": {"pe_fund", "foreigner", "other_corp"}, "coverage"}]}
```
- `date`는 응답에 쓴 날, `dates`는 순위를 매긴 날(최대 60개, 최신 먼저)이다. `total`은 그룹 — 고른 주체의 순매수가 0보다 크고, 그날 시총이 `min_cap`억 원 이상이고, 그 주체의 250일 순위가 있는 종목 — 의 수(`limit` 전)다.
- `rows`는 고른 정렬 순서로 최대 `limit`개이고 `no`는 1부터 매긴다.
- `market_cap`·`amount`는 원 단위 정수다(`amount` = 저장된 백만 원 값 × 1,000,000). `pct`는 % 실수(0.1146 = 0.1146%), `score`는 0~100 실수다(화면이 소수 한 자리로 보인다). `rank`는 고른 주체의 250일 순위, `short_history`는 `window_days < 250`이다. `ref_ranks`는 사모·외국인·기타법인의 250일 순위이고, 없으면 null.
- `name`·`market`(`KOSPI`|`KOSDAQ`)은 종목표에서 읽는다. 종목표에 없으면 `""`와 null.
- `coverage`는 유사 기업 응답의 `coverage`와 같은 모양이다(최근 365일).
- KIS도 AI도 부르지 않는다.

### `GET /api/stocks/{code}/flows?period=1m|3m|6m|1y` (수급)
인자: `code`는 `^[0-9A-Z]{6}$`만 받는다(앞에 0을 채우지 않는다 — `5930`은 422). `period`는 기본 `3m`(1m = 21, 3m = 63, 6m = 126, 1y = 250거래일). 틀리면 아무것도 준비하지 않고 422.
확인 순서: 형식 오류 422 → 준비 실패 503(위의 앞 두 이유) → 종목표에 없는 코드 404 `종목을 찾을 수 없습니다.` → 그 종목의 저장된 행이 하나도 없음 404 `이 종목은 수급 자료가 없습니다.`(화면이 이 문장을 글자 그대로 비교해 안내 화면을 보인다). 수정 종가를 읽다 난 준비 실패는 `주가` 이름 그대로 온다.
→
```
{"stock": {"code", "name", "market"},
 "as_of": "YYYY-MM-DD"|null, "market_cap": 원|null, "window_days": 정수|null,
 "investors": [{"key", "name", "amount": 원|null, "pct": %|null, "rank": 정수|null}],
 "period",
 "series": {"dates": ["YYYY-MM-DD", …], "close": [원|null, …], "flows": {"pe_fund": [원, …], …}}}
```
- `as_of`는 그 종목의 최근 250행 중 순위를 매긴 가장 늦은 날이고, `market_cap`·`window_days`는 그날 값이다. 그런 날이 없으면 셋 다 null이고 `investors`의 값도 모두 null이다.
- `investors`는 주체 11개, 화면 순서다. `pct`는 그날 시총이 0보다 클 때만 있고, `rank`는 `window_days`가 60 미만이면 null이다.
- `series`는 그 종목의 저장된 최근 행에서 기간만큼(행이 적으면 있는 만큼), 오래된 것부터다. `close`는 그날의 수정 종가(주가 이력에 없으면 null), `flows`는 주체 11개 모두 `dates`와 같은 길이의 원 단위 정수 목록이다.
- KIS도 AI도 부르지 않는다.

### `GET /api/freshness` (자료 기준일)
인자 없음.
→ `{"prices": {"as_of": "YYYY-MM-DD"|null, "last_run_at": 시각|null, "last_run_status": "running"|"ok"|"partial"|"failed"|null, "stale": bool, "note": 문장|null}, "flows": {prices와 같은 다섯 키}, "reports": {"latest_at": 시각|null, "stale": bool}, "checked_at": 시각}`. 키는 이 순서다. 시각은 한국 시간 ISO, 초까지(`2026-10-08T09:12:00+09:00` 꼴).
- `as_of`는 마지막 성공(`ok`·`partial`) 실행의 기준일, `last_run_at`·`last_run_status`는 가장 최근 실행(상태와 상관없이)의 시작 시각과 상태다(`prices`는 주가 갱신, `flows`는 수급 갱신). `latest_at`은 분석 대상 리포트 중 가장 최근 `sent_at`.
- `prices.stale`·`flows.stale`은 `note`가 있을 때만 true다. `note`는 다음 중 처음 맞는 하나다.
  - `prices`: `주가가 아직 한 번도 갱신되지 않았습니다` / `마지막 주가 갱신이 실패했습니다` / `주가가 {M}월 {D}일 기준으로 밀려 있습니다. 휴장일이면 정상입니다`
  - `flows`: `수급 자료가 아직 한 번도 갱신되지 않았습니다` / `마지막 수급 갱신이 실패했습니다` / `수급 자료가 {M}월 {D}일 기준으로 밀려 있습니다. 휴장일이면 정상입니다`
  - `reports`에는 문장이 없다.
- 오류: 주가 → 수급 → 리포트 순서로 읽고, 처음 실패한 기능의 503 문장이 나온다(`주가 기능을 지금 쓸 수 없습니다: …` / `수급 기능을 지금 쓸 수 없습니다: …` / `리포트 기능을 지금 쓸 수 없습니다: …`). 아무것도 기억하지 않으므로 원인을 고치면 다음 요청에 회복한다. 화면은 실패하면 회색 `자료 기준일 확인 불가`를 보여 준다.

### `GET /`, `GET /assets/*` (화면 파일)
`frontend/dist`의 빌드 결과. 화면은 주소의 `?view=`로 보기를 고른다: `reports`(기본)·`market`·`review`·`compare`(보고서 비교. 보고서 두 건을 고르기 전에는 리포트 목록이 보인다)·`themes`(테마로 기업 찾기, `&q=<검색어>`를 받는다)·`flows`(수급 랭킹). `web --view`는 앞의 셋만 받는다. `/`는 `index.html`을 `Cache-Control: no-cache`로 준다. 빌드가 없으면 `/`는 503 `프론트엔드를 먼저 빌드해 주세요: cd frontend && npm run build`. `/assets`는 서버를 켤 때 `frontend/dist`가 있었을 때만 연결된다.

## 명령 — `python -m research_desk <명령>`

공통: 저장소 루트에서 실행. 인자가 없거나 틀리면 사용법 + 종료 코드 2, `--help`는 0.

| 명령 | 인자 | 출력 | 종료 코드 |
|---|---|---|---|
| `collect` | `--cutoff-days N` 또는 `--backfill-days N`(같이 못 씀), `--dry-run`, `-v/--verbose` | 로그. 설정 누락 시 stderr `Config error: Missing required env var: <이름>`, 원격 PDF 보관소 설정이 틀리면(켰는데 boto3가 없음 포함) `Config error: PDF 보관소 설정 오류: <이유>`(둘 다 1, 텔레그램에 접속하기 전). 보관소가 켜져 있으면 새 PDF마다 행을 쓰기 전에 보관소에 올리고, 올리기가 실패한 메시지는 실패 기록이 된다 | 0 성공 / 1 전체 실패 / 2 일부 실패 |
| `tag run` | `--batch-size N`, `--model M`, `--dry-run`, `--row-ids 1,2,3`, `--max-concurrent-llm N`, `--worker-id W` | stdout에 배치 JSON 보고(아래 "분류 배치 보고", `worker_id` 포함). 원격 PDF 보관소에 닿지 못한 행은 `storage_errors`로 세고 `pending`으로 되돌린다. `--dry-run`·`--row-ids`가 아닌 실행에서 가져간 행을 하나도 마치지 못했고(`auto`·`review_needed` 모두 0) 그중 하나라도 보관소 때문에 실패했으면(`storage_errors` > 0) 보고를 낸 뒤 stderr 한 줄 `가져간 행을 하나도 분류하지 못했습니다(모두 분류 대기로 되돌렸습니다). PDF 보관소에 닿지 못한 행이 있습니다 — 보관소 접속(네트워크·권한)을 확인한 뒤 다시 실행하세요.`와 1(기다리면 풀리는 상태) | 0 / 4 준비 문제 / 1 |
| `tag inspect` | 없음 | `{"pending", "processing", "auto", "review_needed", "verified", "oos_total", "last_24h"}` | 0 / 4 / 1 |
| `tag escalate` | `--since ISO시각`(필수), `--model M`, `--max-concurrent-llm N` | 대상 없음 `{"escalated": 0, "since": "<받은 값>"}`, 있으면 run과 같은 보고(`worker_id` 키 없음). 고른 행을 하나도 마치지 못했고 그중 하나라도 보관소 때문에 실패했으면 보고를 낸 뒤 stderr 한 줄 `고른 행을 하나도 다시 분류하지 못했습니다. PDF 보관소에 닿지 못한 행이 있습니다 — 보관소 접속(네트워크·권한)을 확인한 뒤 같은 명령을 다시 실행하세요.`와 1(행은 되돌리지 않는다 — 원래 상태 그대로) | 0 / 4 / 1 |
| `tag reset-worker` | `--worker-id W`(필수) | `{"worker_id", "reset_count", "ids"}` | 0 / 4 / 1 |
| `tag requeue` | 대상 조건 `--unreadable`, `--publisher-not-in-dictionary`, `--publisher-filename-mismatch`, `--publisher-type-mismatch`, `--krx-unmatched` 중 하나 이상(없으면 2), `--apply`(없으면 미리 보기) | stdout에 JSON 하나(아래 "`tag requeue` 보고") | 0 정상(대상 0건 포함) / 4 준비 문제(아무것도 바꾸지 않음) / 1 실행 중인 작업 때문에 거절(아무것도 바꾸지 않음)·그 밖의 오류(stdout 비움, stderr 한 줄) / 2 인자 오류 |
| `web` | `--view reports\|market\|review`(기본 reports). 웹 설정 `WEB_HOST`·`WEB_PORT`·`WEB_ALLOWED_HOSTS`·`WEB_ALLOWED_ORIGINS`·`WEB_AUTH_USERS`(`docs/operations.md`) | 첫 줄 `Research Desk: <주소>/?view=<view>` — 주소는 실제 주소(기본 `http://127.0.0.1:8520`, IPv6는 대괄호, `0.0.0.0`·`::`에 묶으면 `http://127.0.0.1:<포트>`·`http://[::1]:<포트>`), 그 뒤 서버 실행. stderr 문구는 아래 "`web`의 stderr 문구" | 0 (Ctrl+C까지 돈다) / 4 서버를 켜지 않음(로그인 없이 바깥에 열리는 설정, 틀린 웹 설정 항목) / 1 `WEB_PORT`가 1~65535의 정수가 아님(파이썬 오류) |
| `web --hash-password <이름>` | 이름은 `[A-Za-z0-9._-]{1,32}`(아니면 2) | 서버를 켜지 않는다. 비밀번호를 두 번 묻고(터미널이면 화면에 보이지 않게, 터미널이 아니면 경고 한 줄 뒤 입력에서 두 줄), stdout에 로그인 항목 한 줄 `<이름>:scrypt.16384.8.1.<소금>.<키>`, stderr에 `WEB_AUTH_USERS`에 넣는 법(여러 명은 쉼표로 한 줄에). `.env`를 읽지 않고 FastAPI·uvicorn을 불러오지 않는다 | 0 / 1 비밀번호가 12자 미만이거나 UTF-8로 1024바이트 초과이거나 NUL 문자가 있음(한 번만 묻는다)·두 번이 다름·읽을 입력이 없음(stdout 비움, stderr 한 줄) / 2 이름 형식 |
| `stocks set-version` | `--as-of YYYY-MM-DD`(필수) | 성공 시 stdout에 새 버전 `KRX@YYYY-MM-DD` | 0 / 4(날짜 형식·종목표 형식 오류, 버전 정보 파일은 그대로) |
| `prices update` | `--codes 005930,080220`(확인용. 쉼표로 나눈 숫자·영문 대문자 6자리, 소문자는 대문자로 바꿈, 그 밖은 2) | 전체 실행: 끝에 요약 한 줄 `주가 갱신 {완료\|일부 완료\|실패}({ok\|partial\|failed}): 기준일 {YYYY-MM-DD\|없음}, 성공 N종목, 실패 M종목[. 설명]` — ok·partial은 stdout, failed는 stderr. `--codes`: stdout에 종목별 계산 결과 JSON `{코드: 스냅샷 행 \| {"stock_code", "flags": ["no_data"], "error"}}`, 이어서 요약 한 줄 `확인용 실행이라 아무것도 저장하지 않았습니다: 기준일 …, 받음 N종목, 못 받음 M종목[. 저장된 스냅샷이 없어 초과수익률을 비웠습니다]`(모두 받으면 stdout, 아니면 stderr) | 0 ok·partial(`--codes`는 모두 받음) / 1 failed·실행 중 오류·접근 토큰 실패(`--codes`는 하나라도 못 받음) / 4 준비 문제. Ctrl+C는 실행 기록을 failed로 닫고 인터프리터의 중단 코드로 끝난다(PowerShell에서 -1073741510) |
| `peers build` | `--fiscal-year N`(기본 `PEERS_FISCAL_YEAR`), `--codes 005930,080220`(쉼표·공백으로 나눔, 대문자로 바꿈, 숫자·영문 대문자 6자리가 아니면 2), `--limit n`(1 이상 정수, 대상 중 종목코드 순 앞 n곳), `--pilot` | stdout에 요약 JSON `{"build_id", "status", "fiscal_year", "profile_version", "embed_model", "eligible", "profiled", "failed", "reused", "extracted", "kept_previous": [{"stock_code", "reason"}], "embedded": {"companies", "segments"}, "tokens": {"input", "output", "embedding"}}`. `--pilot`은 그 앞에 대상 회사마다 회사·부문 유사도 상위 10 표를 찍는다. 대상이 아닌 `--codes`는 stderr `대상이 아니어서 뺀 종목: …` | 0 done·pilot / 1 incomplete·대상 없음·분류 작업 진행 중·다른 빌드 진행 중·실행 중 오류·Ctrl+C / 4 준비 문제 |
| `flows update` | `--codes 005930,080220`(확인용. 형식은 `prices update`와 같다) | 전체 실행: 끝에 요약 한 줄 `수급 갱신 {완료\|일부 완료\|실패}({ok\|partial\|failed}): 기준일 {YYYY-MM-DD\|없음}, 성공 N종목, 실패 M종목, 순위 매긴 날 K일[. 설명]` — ok·partial은 stdout, failed는 stderr. `--codes`: stdout에 종목별 JSON `{코드: {"as_of", "window_days", "amounts": {주체 키: 원}, "ranks": {주체 키: 정수\|null}, "short_history", "institution_gap": 백만 원} \| {"error": 이유}}`(`ranks`는 창이 60일 미만이면 모두 null, `institution_gap`은 (금융투자 + 보험 + 투신 + 사모 + 은행 + 기타금융 + 연기금) − 기관합계), 이어서 요약 한 줄 `확인용 실행이라 아무것도 저장하지 않았습니다: 기준일 …, 받음 N종목, 못 받음 M종목`(모두 받으면 stdout, 아니면 stderr) | 0 ok·partial(`--codes`는 모두 받음) / 1 failed·시작 거절·접근 토큰 실패·실행 중 오류(`--codes`는 하나라도 못 받음) / 4 준비 문제. Ctrl+C는 `prices update`와 같다 |
| `peers inspect` | 없음 | `{"profiles": [{"fiscal_year", "profile_version", "status", "count", "input_tokens", "output_tokens"}], "tokens": {"input", "output"}, "builds": [최근 빌드 10개, 백분위표·용어표 제외]}` | 0 / 4(DB 설정 없음) |
| `pdfs audit` | `--hash`(파일을 모두 읽어 SHA-256도 DB와 비교) | stdout에 JSON 하나(아래 "`pdfs` 보고"). 진행은 stderr(파일 이름 없음). 보관소 설정은 보지 않는다 | 0 문제 없음 / 1 문제 있음·중단·실행 중 오류 / 4 준비 문제 / 2 인자 오류 |
| `pdfs push` | `--dry-run`, `--limit N`(1 이상), `--concurrency N`(1~32, 기본 8) | 같음 | 같음(올리기가 잇달아 실패해 멈춰도 1) |
| `pdfs verify` | `--sample N`(0 이상, 기본 0) | 같음 | 같음 |
| `doctor` | `--profile full\|web`(기본 full), `--json` | 설치 점검 표(아래 "`doctor` 보고"), `--json`이면 JSON 하나. 둘 다 stdout, stderr는 비어 있다. 아무것도 바꾸지 않는다 | 0 필수 점검이 모두 정상 / 4 필수 점검 중 정상이 아닌 것이 있음 / 2 인자 오류 |

### 분류 배치 보고 (`tag run`, `tag escalate`)

- 키(이 순서): `model, processed, auto, review_needed, confidence{high, medium, low}, oos{foreign, fund, digital, private, ir_self}, review_reasons, transient_errors, deadline_errors, unhandled_errors, storage_errors, page_image, page_image_unsupported, publisher_suspect, dry_run, batch_size`, `--dry-run`이면 `rows`, `tag run`은 마지막에 `worker_id`.
  - `storage_errors`: 원격 PDF 보관소에 닿지 못해(접속·권한·보관소 오류, 받기가 시간 안에 끝나지 않음, 실행 중에 보관소 클라이언트를 만들지 못함) 읽지 못하고 `pending`으로 되돌린 행 수(`--dry-run`·`--row-ids`·`tag escalate`는 되돌리지 않는다). 그 행에는 분류 결과를 쓰지 않는다. `processed`에 들어간다.
  - `review_reasons`: 검토 사유 4가지(`first_page_unreadable`, `llm_refusal`, `type_indeterminate`, `krx_unmatched_in_scope`)별 건수. 덧붙는 메모는 세지 않는다.
  - `page_image`: 1쪽 그림으로 AI에게 물은 행 수. `page_image_unsupported`: 그림이 필요했지만 분류 모델이 그림을 받지 못한 행 수. `publisher_suspect`: 발행처 의심 표시가 붙은 행 수. 모두 정수다.
  - `rows`(`--dry-run`만): 처리한 행마다 `{"id", "tagging_status", "tagging_confidence", "report_type", "publisher", "publisher_type", "tagging_notes"}`(썼다면 들어갔을 값), 오류 난 행은 `{"id", "error", "detail"}`(`error`는 `transient`·`deadline_exceeded`·`unhandled`·`storage_unavailable`). `--dry-run`이 아니면 `rows`가 없다.
- 가져간 행이 없으면 빈 보고 `{"model", "processed": 0, "auto": 0, "review_needed": 0, "confidence", "oos", "review_reasons": {}, "transient_errors": 0, "deadline_errors": 0, "unhandled_errors": 0}`(`tag run`은 `worker_id`도). `storage_errors`·`page_image`·`page_image_unsupported`·`publisher_suspect`·`dry_run`·`batch_size`·`rows`가 없다.
- `tag escalate`는 대상이 없으면 한 줄 `{"escalated": 0, "since": "<받은 값>"}`이고, 있으면 위 보고에서 `worker_id`만 없다.

### `tag requeue` 보고

- 미리 보기(기본, 아무것도 쓰지 않음): `{"mode": "preview", "selected": {…}, "skipped": {…}, "total": n, "publisher_values": {…}, "unknown_filename_tags": {…}}`.
- 적용(`--apply`): `{"mode": "apply", "selected": {…}, "skipped": {…}, "total": n, "requeued": n, "backup_file": "<백업 파일 절대 경로>"|null}`.
- `selected`: 고른 조건만, 조건 이름(`unreadable`, `publisher_not_in_dictionary`, `publisher_filename_mismatch`, `publisher_type_mismatch`, `krx_unmatched`, 이 순서)별 행 수. 한 행이 여러 조건에 맞으면 각각 센다.
- `skipped`: `--unreadable`을 골랐을 때만 `{"unreadable_no_page": n}`(메모는 맞지만 지금 1쪽 그림을 만들 수 없어 고르지 않은 행 수), 아니면 `{}`.
- `total`: 중복 없는 대상 행 수. `requeued`: 실제로 `pending`으로 되돌린 행 수(그사이 바뀐 행은 빠지므로 `total`보다 작을 수 있다).
- `publisher_values`: 대상 행의 지금 발행처 값별 건수(비어 있으면 `(null)`), 많은 순. `unknown_filename_tags`: 고른 조건과 상관없이 분류된 행(`auto`·`review_needed`·`verified`) 전체에서 사전에 없는 파일 이름 표기별 건수, 많은 순.
- 대상이 0건인 적용은 백업도 쓰기도 없이 `"requeued": 0, "backup_file": null`, 종료 코드 0이다.
- 백업 파일: `<저장소>/backups/requeue/requeue-YYYYMMDD-HHMMSS.csv`(같은 초면 `-1`, `-2` …). UTF-8(BOM 없음), 칸은 `id`, `file_name`, `tagging_status`, `tagged_at`과 되돌리며 비우는 나머지 칸 전부(머리줄에 칸 이름), 값은 Postgres 글자 그대로(배열은 `{…}`), NULL은 따옴표 없는 빈 칸. 기록용이다 — 백업에서 되돌리는 명령은 없다.
- stdout이 저장된 값의 글자를 못 보여 주는 코드 페이지면 같은 JSON을 `\uXXXX`로 이스케이프해 낸다.
- 1로 끝날 때 stderr 한 줄: `백업 파일을 쓰지 못해 아무것도 바꾸지 않았습니다: <이유>` / `되돌린 행 수(<n>)가 다시 확인한 행 수(<m>)와 달라 모두 취소했습니다. 아무것도 바뀌지 않았습니다.` / `tag requeue를 마치지 못했습니다: <예외 이름>: <내용>`.
- 조건이 없으면 사용법과 함께 `대상 조건을 하나 이상 고르세요: --unreadable, --publisher-not-in-dictionary, --publisher-filename-mismatch, --publisher-type-mismatch, --krx-unmatched`, 종료 코드 2.

### `pdfs` 보고 (`pdfs audit`, `pdfs push`, `pdfs verify`)

셋 다 AI를 부르지 않고 DB에 쓰지 않는다. 끝까지 돌면(Ctrl+C·멈춤 포함) stdout에 JSON 하나를 낸다.
- 공통 키(Ctrl+C가 결과를 받는 순간에 들어와도, 이미 끝난 파일의 결과는 센다): `command`(`audit`·`push`·`verify`), 아래 명령별 키, `problems{종류: 건수}`(명령마다 정해진 종류가 0이어도 모두 나온다), `problem_total`, `notices{종류: 건수}`(문제가 아닌 알림), `examples{종류: [예, 최대 20개]}`(건수가 있는 종류만. 행이면 `{"id", "file_path", …}`), `interrupted`(Ctrl+C로 멈췄으면 `true`), `stopped`(`null` 또는 `"upload_failures"`).
- 공통 문제·알림: `bad_path`(`file_path`가 비었거나 저장 폴더 밖이거나 `.pdf`가 아님), `duplicate_path`(앞 행과 같은 파일을 가리키는 행, 예에 `same_as_id`. `audit`은 문제, `push`·`verify`는 알림), `no_db_hash`(행에 SHA-256이 없음, 알림).
- `audit`: `rows`(DB 행 수), `files`(겹치지 않는 올바른 경로 수), `hash_checked`, `storage_dir_exists`, `present`(파일이 있는 수), `db_bytes`(DB 크기 합). 문제 `bad_path`, `duplicate_path`, `missing`, `read_failed`(예에 `error`), `size_mismatch`(`db_size`, `local_size`), `hash_mismatch`(`--hash`만, 크기가 같을 때). 알림 `local_only`(어느 행도 가리키지 않는 저장 폴더의 파일, 예는 `{"file"}`), `no_db_size`, `no_db_hash`(`--hash`만).
- `push`: `dry_run`, `limit`(없으면 `null`), `concurrency`, `rows`, `files`, `remote_before`(시작 때 보관소 개체 수), `uploaded`, `uploaded_bytes`, `would_upload`(`--dry-run`), `already`(같은 크기·ETag가 파일 MD5인 개체가 이미 있음), `reasons{missing, size, etag}`(올린·올릴 이유: 없음·크기 다름·ETag 다름), `deferred`(올릴 것이지만 `--limit`을 넘음), `unchecked`(한도·중단·멈춤으로 보지 못함), `limit_reached`. 문제 `bad_path`, `missing_local`, `read_failed`(예에 `error` — 해시를 재다가, 또는 재고 나서 올리려고 열 때 파일이 잠겼거나 사라짐. 그 파일만의 문제로 세고 나머지는 계속 올린다), `size_mismatch`(파일 크기가 행과 다름 — `audit`처럼 크기를 먼저 보고, SHA-256이 같아도 올리지 않음), `hash_mismatch`(크기는 같은데 SHA-256이 행과 다름; 둘 다 올리지 않고 예에 `db_size`·`local_size`), `upload_failed`(예에 `error` — 보관소 주소·키 없는 한 줄). 알림 `duplicate_path`, `no_db_hash`. `files` = `uploaded`(또는 `would_upload`) + `already` + `deferred` + `unchecked` + `bad_path`·`duplicate_path`를 뺀 문제 수.
- `verify`: `rows`, `files`, `remote_objects`(보관소 개체 수), `present`, `etag_checked`(이 PC의 파일 MD5와 ETag를 비교한 수), `size_only`(파일이 없어 크기만 본 수), `--sample`이면 `sample{requested, checked, matched, edge_cases{plus, percent, ampersand, hash, space, fullwidth_bracket, decomposed_hangul, largest: 행 id|null}}`(`fullwidth_bracket`은 전각 괄호 `［`가 든 이름). 문제 `bad_path`, `missing_remote`, `size_mismatch`(`db_size`, `remote_size`), `etag_mismatch`(`etag`, `local_md5`, `multipart` — 이 PC에 파일이 없어도 ETag가 한 번의 PUT의 md5 모양(16진수 32자)이 아니면(여러 조각 `…-N`·다른 모양) `local_md5: null`로 센다. 그런 개체는 어떤 내려받기로도 내용을 확인할 수 없다), `read_failed`, `sample_mismatch`(받은 파일의 SHA-256이 DB와 다름), `sample_failed`(받지 못함, `error`). 알림 `duplicate_path`, `remote_only`(어느 행도 가리키지 않는 보관소 개체, 예는 `{"name"}` — 앞머리를 뺀 이름), `no_db_size`(보관소에 있는데 행에 크기가 없음), `no_db_hash`.
- stdout이 파일 이름의 글자를 못 보여 주는 코드 페이지면 같은 JSON을 `\uXXXX`로 이스케이프해 낸다.
- stderr: 진행 줄 `pdfs <하위 명령>: …`(5초에 한 번, 파일 이름 없음). Ctrl+C면 `중단했습니다. 그때까지의 결과를 냅니다.`, 잇단 실패로 멈추면 `올리기가 20번 잇달아 실패해 멈췄습니다. 마지막 오류: <이유>`.
- 준비 문제(4, stdout 비움, 아무것도 읽거나 올리지 않음): `PDF 명령(pdfs <하위 명령>)을 시작하지 않았습니다. 이유: <이유>`. 이유는 이 순서로 `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다` → (`push`·`verify`만) `PDF 보관소 설정 오류: <이유>`(`tag run`과 같은 이유 문장, 꺼져 있으면 `원격 보관소가 꺼져 있습니다(STORAGE_REMOTE=s3가 아닙니다)`). 보관소를 켰는데 boto3가 설치되어 있지 않은 것도 이 설정 확인이 DB를 읽기 전에 찾는다(`PDF 보관소 설정 오류: boto3가 설치되어 있지 않습니다(pip install -r requirements.txt)`, `tag`·`collect`·웹도 같은 이유 문장).
- 실행 중 오류(1, stdout 비움): `PDF 명령(pdfs <하위 명령>)을 마치지 못했습니다: <예외 이름>: <내용>` — 보관소 목록을 못 읽음(열쇠가 틀림 `InvalidAccessKeyId`·`AccessDenied` 포함), DB를 못 읽음 등. 보관소 문장에는 주소·키가 들어가지 않는다.

### `doctor` 보고

새로 설치한 PC나 컨테이너에 무엇이 빠졌는지 본다. 파일을 쓰지 않고, AI·KIS·텔레그램에 접속하지 않고, DB 표의 행을 읽지 않는다. `.env`는 시작할 때 한 번 읽는다(있으면. 이미 있는 환경 변수가 이긴다 — 컨테이너처럼 `.env` 없이 환경 변수만 있어도 된다). 비밀 값은 출력하지 않고 설정 이름만 쓴다.

- 점검마다 `정상`·`문제`·`건너뜀` 중 하나와 한국어 한 줄(찾은 것, 또는 고치는 법). 점검 안에서 예상하지 못한 오류가 나면 그 점검만 `문제`(`점검 중 예상하지 못한 오류가 났습니다(<예외 이름>)`)이고 나머지는 계속 본다.
- 점검과 프로필(필수 / 선택 / -: 그 프로필에서는 보지 않고 `건너뜀`):

| 키 | 항목 | full | web | 보는 것 |
|---|---|---|---|---|
| `settings` | 설정 값 | 필수 | 필수 | `SUPABASE_URL`·`SUPABASE_SERVICE_KEY`(full은 `SUPABASE_DB_URL`도). 빈 값은 없는 것 |
| `db_rest` | DB 연결(REST) | 필수 | 필수 | 먼저 이 PC에서 키 모양만 본다(네트워크·서명 확인 없음, 키 내용은 찍지 않음): 옛 모양 키(점으로 나뉜 세 조각, JWT)에 적힌 역할(`role`)이 `service_role`이 아니거나 키가 `sb_publishable_`로 시작하면 키를 보내지 않고 `문제`(`서비스 키 자리에 다른 종류의 키가 들어 있습니다. …`). 그다음 `GET <SUPABASE_URL>/rest/v1/`을 서비스 키로 한 번(5초). `SUPABASE_URL`이 `https://`가 아니면(이 PC의 `http://127.0.0.1`·`http://localhost`만 예외) 키를 보내지 않고 `문제`. 200이고 답이 JSON이면 정상 — 역할이 `service_role`로 읽힌 키는 `Supabase REST가 서비스 키로 답했습니다`, 역할을 읽을 수 없는 키(새 모양 `sb_secret_…` 등)는 `Supabase REST가 답했습니다`만. JSON이 아닌 200(주소가 다른 웹 페이지)은 `문제`, 401·403은 키 거부. 설정이 없으면 `건너뜀` |
| `db_direct` | DB 직접 연결과 표 | 필수 | - | `SUPABASE_DB_URL`로 연결(5초)해 `public`의 표·DB 함수 이름만 읽어 필요한 표 15개·DB 함수 4개(`migrations/*.sql`이 만드는 것)와 맞춰 본다 |
| `stock_list` | 종목표 버전 | 필수 | 필수 | `KRX_CSV_PATH`를 읽고 버전 정보 파일과 지문이 맞는지 |
| `pdf_store` | PDF 보관소 | 필수 | 필수 | `STORAGE_BASE_DIR`가 있는 폴더인지. 원격 보관소가 켜져 있으면 설정이 맞는지와 버킷 확인 요청(`head_bucket`) 한 번(한 번만 시도, 5초) — 빈 버킷도 정상 |
| `frontend` | 화면 빌드 | 필수 | 필수 | `frontend/dist/index.html`(파일)과 `frontend/dist/assets`(폴더)가 둘 다 있는지 — 웹 서버가 켜지고 화면을 내주는 데 둘 다 필요하다(`assets`가 없으면 `web`이 켜지다 멈춘다) |
| `web_start` | 웹 시작 규칙 | 필수 | 필수 | `web` 명령과 같은 규칙으로 서버가 켜질지(로그인 없이 바깥에 열리면 `문제`, 이유는 `web`의 문구 그대로) |
| `favorites` | 관심 기업 파일 | 필수 | 필수 | 웹앱과 같은 규칙으로 정한 관심 기업 파일 자리(`FAVORITES_PATH`, 앞뒤 빈칸 무시, 없으면 홈 폴더의 `.review_viewer/favorites.json`)가 폴더면 `문제`(기업 목록이 503이 된다). 파일이 있거나 아직 없으면 정상(열지 않는다) |
| `ai_keys` | AI 키 | 선택 | 선택 | `OPENAI_API_KEY`·`ANTHROPIC_API_KEY` 중 있는 것. web은 분석 모델(`LLM_MODEL_PHASE2`, 비어 있으면 분석 기능의 기본 모델 `gpt-6-luna`)이 `codex:`이거나 그 모델의 키가 없으면 `문제` |
| `telegram` | 텔레그램 | 선택 | - | `TELEGRAM_API_ID`(숫자)·`TELEGRAM_API_HASH`·`TELEGRAM_CHANNEL`과 세션 파일 `sessions/<TELEGRAM_SESSION_NAME, 비어 있으면 samstudy>.session`이 있는지(열지 않는다) |
| `kis` | KIS 키 | 선택 | - | `KIS_APP_KEY`·`KIS_APP_SECRET`이 있는지(`KIS_TOKEN_CACHE`가 없으면 알림 한마디) |
| `codex` | codex CLI | 선택 | - | `CODEX_BIN`이 가리키는 것, 없으면 PATH의 `codex` |
| `git_hooks` | git 커밋 검사 | 선택 | - | git으로 받은 폴더일 때만 `git config --get core.hooksPath`가 `.githooks`인지(5초). 아니면 `건너뜀` |

- 네트워크 점검 셋은 시간 한도가 있어 막힌 네트워크에서도 몇 초 안에 `문제`로 끝난다(모두 막혀도 15초 남짓). 오류는 예외 이름만 쓴다(주소·키·비밀번호 없음). 보관소 오류는 `PDF 보관소 요청이 실패했습니다: head_bucket (<예외 이름> <코드> HTTP <상태>)`.
- 표: 첫 줄 `Research Desk 설치 점검 (프로필: <프로필>, .env 파일: 읽음|없음(환경 변수만))`, 빈 줄, 머리줄 `상태  구분  항목  설명`, 점검마다 한 줄(한글은 두 칸으로 세어 열을 맞춘다), 빈 줄, `결과: 필수 점검 N개가 모두 정상입니다. 준비됨(종료 코드 0)` 또는 `결과: 필수 점검 N개 중 M개가 정상이 아닙니다(<항목>, …). 준비 안 됨(종료 코드 4)`. 선택 점검에 문제가 있으면 마지막에 `선택 점검의 문제 K개는 그 일을 이 PC에서 하지 않으면 그대로 둬도 됩니다`.
- `--json`: `{"profile", "env_file": true|false, "ready": true|false, "exit_code": 0|4, "checks": [{"key", "title", "need": "required"|"optional"|"off", "status": "ok"|"problem"|"skipped", "status_label": "정상"|"문제"|"건너뜀", "detail"}]}`(점검 순서는 위 표와 같다).
- 필수 점검이 `건너뜀`이어도(앞의 설정이 없어 보지 못함) 정상이 아니므로 4다.

### 준비 문제(4)의 stderr 문구

4는 다시 실행해도 저절로 풀리지 않는 준비 문제다(아무것도 바꾸지 않았다 — 안내대로 고친 뒤 다시 실행한다). `tag run`·`tag escalate`는 행을 가져가기 전에 이 중 하나를 찍고 끝난다:
- 키 누락: `<변수> is required` (예: `ANTHROPIC_API_KEY is required`)
- `SUPABASE_DB_URL` 누락: `SUPABASE_DB_URL is required` (`tag inspect`·`tag reset-worker`도 같다)
- codex CLI 없음: `codex CLI not found for model <모델>`
- 종목표 파일 없음·못 읽음·머리줄 틀림: `종목표 파일을 읽을 수 없습니다: <이유>`
- 종목표 지문 불일치·버전 정보 없음: `종목표 파일 내용이 버전 정보와 다릅니다. 종목표를 바꿨다면 python -m research_desk stocks set-version --as-of <자료 기준일, YYYY-MM-DD>를 실행한 뒤 다시 시작하세요.`
- 원격 PDF 보관소 설정이 틀림(`STORAGE_REMOTE`가 비어 있지도 `s3`도 아님, 켰는데 필요한 값이 없음, 주소·버킷·지역·앞머리 형식이 틀림): `PDF 보관소 설정 오류: <이유>` — 이유에는 변수 이름만 들어가고 값은 들어가지 않는다(예: `STORAGE_S3_BUCKET 값이 없습니다(STORAGE_REMOTE=s3이면 필요합니다)`, `STORAGE_REMOTE는 비워 두거나 s3여야 합니다`). 보관소에 접속해 보지는 않는다.

**`web`의 stderr 문구.**
- 서버를 켜지 않음(4, stdout 비움, uvicorn과 앱을 불러오기 전): `웹 서버를 켜지 않았습니다. 이유: <이유>`. 이유는 이 순서로 처음 걸린 하나다:
  - `WEB_HOST는 묶을 주소 하나여야 합니다(예: 127.0.0.1, 0.0.0.0 — http://·포트·대괄호 없이)`
  - `WEB_AUTH_USERS`의 항목 오류(해시는 보이지 않는다): `WEB_AUTH_USERS의 <n>번째 항목이 비어 있습니다(쉼표를 확인하세요)` / `…의 <n>번째 항목이 '이름:해시' 모양이 아닙니다` / `…의 <n>번째 항목의 이름은 영문·숫자·.·_·- 1~32자여야 합니다` / `…의 <n>번째 항목의 해시가 web --hash-password로 만든 모양(scrypt.16384.8.1.…)이 아닙니다` / `…의 <n>번째 항목의 해시의 매개변수가 정해진 값(scrypt.16384.8.1)과 다릅니다` / `…의 <n>번째 항목의 이름이 <m>번째 항목과 같습니다`
  - `WEB_ALLOWED_HOSTS`: `WEB_ALLOWED_HOSTS의 <n>번째 항목이 비어 있습니다(쉼표를 확인하세요)` / `WEB_ALLOWED_HOSTS에 *(모든 호스트 허용)는 쓸 수 없습니다` / `WEB_ALLOWED_HOSTS의 <n>번째 항목은 호스트 이름이나 IP 주소 하나여야 합니다(http://·포트·경로 없이, IPv6는 [::1]처럼 대괄호 안에)`
  - `WEB_ALLOWED_ORIGINS`: 빈 항목·`*`은 위와 같은 모양(`모든 출처 허용`) / `WEB_ALLOWED_ORIGINS의 <n>번째 항목은 https://호스트[:포트] 모양이어야 합니다(경로 없이)`
  - 닫힌 채 시작: `로그인 사용자(WEB_AUTH_USERS) 없이 바깥에서 열 수 있게 설정했습니다(<까닭>). python -m research_desk web --hash-password <이름>으로 사용자를 만들어 WEB_AUTH_USERS에 넣거나, 그 설정을 지우세요` — 까닭은 `WEB_HOST가 루프백 주소가 아님`, `WEB_ALLOWED_HOSTS가 있음`, `WEB_ALLOWED_ORIGINS가 있음` 중 걸린 것을 `, `로 잇는다.
- 서버를 켜면서 찍는 줄(서버는 그대로 돈다): 로그인이 켜지면 `로그인을 켰습니다(사용자 <n>명). 브라우저가 이름과 비밀번호를 묻습니다. Basic 로그인은 비밀번호를 암호화하지 않으므로 다른 기기에서는 HTTPS 주소로만 들어오게 하세요.`, 루프백이 아닌 곳에 묶으면 `주의: WEB_HOST=<값> — 이 PC 밖에서도 암호화 없는 http로 이 서버에 닿을 수 있습니다. 동료에게는 HTTPS 주소(터널·프록시)만 알려 주세요.`, 이 PC가 아닌 `http://` 출처마다 `주의: WEB_ALLOWED_ORIGINS의 <출처>은 암호화되지 않은 http입니다. 그 주소로 로그인하면 비밀번호가 그대로 오갑니다 — https로 바꾸세요.`
- 로그인이 켜져 있는 동안: `<시각> 웹 쓰기 요청: <이름> <메서드> <경로> <상태>`(로그인한 사용자의 GET·HEAD·OPTIONS가 아닌 요청마다, 경로의 제어 문자는 `?`. `<상태>`는 답의 상태 코드다 — 답을 보낸 뒤에 쓰므로 출처·호스트 검사가 거절한 쓰기(403·400)나 없는 주소(404)도 실제로 돈 쓰기(200·409 등)와 구별된다. 답을 시작하기 전에 예외가 나면 503(서버가 내는 답), 답 전에 브라우저가 끊으면 `-`), `<시각> 웹 로그인 실패: <이름|?> (<접속 주소>)`(틀린 비밀번호·모르는 이름마다, 접속 주소는 실제로 연결한 쪽 — `X-Forwarded-For`는 보지 않는다 — 이고 제어 문자는 `?`). 비밀번호·머리글은 찍지 않는다. 그 밖에 uvicorn이 찍는 줄은 uvicorn의 것이다.

**`prices update`의 stderr 문구.**
- 준비 문제(4, 이 순서로 확인하고 KIS·DB를 부르지 않는다): `주가 갱신을 시작하지 않았습니다. 이유: <이유>`. 이유는 `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다` → `KIS 접속 설정(KIS_APP_KEY, KIS_APP_SECRET)이 없습니다` → `종목표 파일을 읽을 수 없습니다 (<원인>)`. 종목표 버전 불일치는 보지 않는다.
- 접근 토큰을 못 받음(1): 전체 실행은 요약 줄 끝이 `KIS 접근 토큰을 받지 못했습니다 (<이유>). 아무 종목도 받지 않았고 스냅샷을 바꾸지 않았습니다`, `--codes`는 stdout 없이 `확인용 실행이라 아무것도 저장하지 않았습니다: KIS 접근 토큰을 받지 못했습니다 (<이유>). 아무 종목도 받지 않았습니다`.
- 받지 못한 종목마다 경고 한 줄 `주가를 받지 못했습니다: <코드> (<이유>)`. 실패가 20%를 넘으면 요약 줄 끝이 `못 받은 종목이 20%를 넘어 스냅샷을 바꾸지 않았습니다[. 기준을 넘은 뒤 남은 N종목은 받지 않았습니다]`, partial이면 `못 받은 종목은 이전 값을 유지합니다`.
- `PRICES_MAX_CALLS_PER_SEC`가 0보다 큰 수가 아니면 파이썬 오류와 함께 1(호출 전).

**`flows update`의 stderr 문구.**
- 준비 문제(4, 이 순서로 확인하고 KIS·DB를 부르지 않는다): `수급 갱신을 시작하지 않았습니다. 이유: <이유>`. 이유는 `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다` → `KIS 접속 설정(KIS_APP_KEY, KIS_APP_SECRET)이 없습니다` → `종목표 파일을 읽을 수 없습니다 (<원인>)`. 종목표 버전 불일치는 보지 않는다.
- 시작하지 않음(1, 전체 실행과 `--codes` 모두, 아무것도 바꾸지 않음): `주가 갱신이 진행 중이라 수급 갱신을 시작하지 않았습니다. 주가 갱신이 끝난 뒤 다시 실행하세요.` / `다른 수급 갱신(실행 <번호>)이 진행 중입니다. 끝난 뒤 다시 실행하세요.` 시작한 지 2시간이 넘은 `running`은 무시한다.
- 접근 토큰을 못 받음(1): 전체 실행은 요약 줄 끝이 `KIS 접근 토큰을 받지 못했습니다 (<이유>). 아무 종목도 받지 않았습니다`, `--codes`는 stdout 없이 `확인용 실행이라 아무것도 저장하지 않았습니다: KIS 접근 토큰을 받지 못했습니다 (<이유>). 아무 종목도 받지 않았습니다`.
- 기준 종목을 못 받음(1): 요약 줄 끝이 `기준 종목(005930)을 받지 못해 거래일을 정할 수 없습니다 (<이유>). 다른 종목은 받지 않았습니다`(실행 기록의 메시지도 같다).
- 받지 못한 종목마다 경고 한 줄 `수급을 받지 못했습니다: <코드> (<이유>)`. 실패가 20%를 넘으면 요약 줄 끝이 `못 받은 종목이 20%를 넘어 순위를 매기지 않았습니다[. 기준을 넘은 뒤 남은 N종목은 받지 않았습니다]`, partial이면 `못 받은 종목은 다음 실행에서 다시 받습니다`.
- `FLOWS_MAX_CALLS_PER_SEC`가 0보다 큰 수가 아니면 파이썬 오류와 함께 1(호출 전).

**`peers build`의 stderr 문구.**
- 준비 문제(4, 이 순서로 확인하고 빌드를 시작하지 않는다): `DB 접속 설정(SUPABASE_URL, SUPABASE_SERVICE_KEY)이 없습니다` → 프로필 모델·재처리 모델의 키 `<변수>가 설정되지 않았습니다`(codex 모델이면 `codex CLI를 찾을 수 없습니다(모델 <모델>). 설치한 뒤 codex login으로 로그인하세요`) → `OPENAI_API_KEY가 설정되지 않았습니다` → `사업보고서 DB(MongoDB)에 접속하지 못했습니다. MongoDB가 켜져 있는지와 DART_MONGO_URL을 확인하세요` → `종목표 파일을 읽을 수 없습니다: <이유>` 또는 분류 명령과 같은 종목표 버전 불일치 문장 → `동의어표(features/peers/synonyms.yaml)를 읽을 수 없습니다: <이유>` → `<연도> 회계연도 사업보고서 중 parser_version 0.2.0 이상인 문서가 없습니다. DART 수집을 먼저 하세요` → 리포트 기능의 준비 실패 `리포트 기능을 지금 쓸 수 없습니다: …`.
- 시작하지 않음(1): `분류 작업이 진행 중이라 유사도 계산을 시작하지 않았습니다. 분류가 끝난 뒤 다시 실행하세요.` / `다른 유사도 계산(빌드 <번호>)이 진행 중입니다(마지막 진행 <시각>). 끝난 뒤 다시 실행하세요.`
- 6시간 넘게 진행이 없는 `running` 빌드는 stderr에 아무것도 찍지 않고 `failed`로 바꾼 뒤 새 빌드를 시작한다. 그 빌드 기록의 `message`는 `6시간 넘게 진행이 없어 실패로 정리했습니다.`다(`peers inspect`로 본다).
- 대상 회사가 하나도 없으면 `대상 회사가 없습니다.`, 빌드는 failed로 닫히고 요약 JSON도 찍힌다(1).
- 실행 중 오류: 파이썬 오류 내용, 이어서 `유사도 계산 중 오류가 났습니다(<오류>). <빌드 안내>`(1). Ctrl+C: `유사도 계산이 중단되었습니다. <빌드 안내>`(1). 빌드 안내는 `빌드 번호 <번호>의 상태를 실패(failed)로 바꿨습니다.` 또는 `빌드는 시작하지 않았습니다.` 또는 상태를 못 바꿨을 때 `빌드 번호 <번호>의 상태를 바꾸지 못했습니다. 6시간이 지나면 다음 실행이 실패로 정리합니다.` 또는 빌드를 마감한 뒤에 난 오류·중단이면 `빌드 번호 <번호>는 그 전에 <상태> 상태로 마감됐습니다.`(빌드는 그 상태 그대로다).
- 빌드를 마친 뒤 오래된 빌드 정리가 실패하면 `경고: 빌드는 마쳤지만 오래된 빌드 정리 중 오류가 났습니다(다음 빌드 때 다시 정리합니다): <오류>` — 종료 코드는 빌드 상태대로다.
- 숫자 설정(`PEERS_FISCAL_YEAR`, `PEERS_MAX_CONCURRENT_LLM`, `PEERS_PER_COMPANY_TIMEOUT_S`)이 숫자가 아니면 파이썬 오류와 함께 1(준비 확인 전). 웹 패키지(FastAPI)가 없으면 분류 진행 확인에서 `ModuleNotFoundError`로 1.

**`tag requeue`의 stderr 문구.** DB에 닿기 전에 이 순서로 확인하고, 하나라도 걸리면 그 한 줄을 찍고 끝난다(어떤 행도 바꾸지 않았다). 종료 코드는 줄마다 적었다:
- `SUPABASE_DB_URL is required` (4)
- 발행처 사전을 못 읽음·사전 규칙 위반: `발행처 사전을 읽을 수 없습니다: <이유>` (4)
- `--unreadable`인데 분류 모델(`LLM_MODEL_DEFAULT`)이 그림을 못 받음: `지금 분류 모델 <모델>은(는) 그림을 받지 못해 --unreadable 행을 되돌려도 다시 못 읽음이 됩니다. LLM_MODEL_DEFAULT를 그림을 받는 모델로 바꾼 뒤 다시 실행하세요.` (4)
- `--unreadable`인데 원격 PDF 보관소 설정이 틀림: `PDF 보관소 설정 오류: <이유>` (4, `tag run`과 같은 문구). 1쪽 확인 중 보관소에 닿지 못하거나 받은 파일을 PDF 폴더에 쓰지 못하면 DB에 닿은 뒤라 `tag requeue를 마치지 못했습니다: <예외 이름>: <이유>` (1, 아무것도 바꾸지 않음. 예외 이름은 `StorageUnavailable`·`PermissionError`·`OSError` 등)
- `--apply`인데 프로세스 목록을 못 읽음: `프로세스 목록을 읽을 수 없어 실행 중인 작업을 확인하지 못했습니다. 아무것도 바꾸지 않았습니다: <이유>` (4)
- `--apply`인데 이 PC에서 작업이 돌고 있음: `실행 중인 작업이 있어 아무것도 바꾸지 않았습니다. 다음을 끈 뒤 다시 실행하세요: <작업> PID <번호>` (1 — 그 작업이 끝나거나 꺼지면 풀리는 상태) — 작업 이름은 `백필(run-batches.ps1 또는 research_desk tag run)`, `재처리(research_desk tag escalate)`, `수집(research_desk collect)`, `웹앱(research_desk web)`이고, 여럿이면 ` / `로 잇는다.

## 스크립트 — `scripts/*.ps1` (Windows PowerShell 5.1)

| 스크립트 | 인자 | 종료 코드 |
|---|---|---|
| `run-batches.ps1` | `-Iterations N`(기본 5), `-BatchSize N`(0이면 설정 기본값), `-MaxRetries N`(기본 2), `-RetrySleepS N`(기본 3), `-Python <경로>`; 환경 변수 `RESEARCH_DESK_PY` | 0 모두 완료 / 1 한 배치가 모든 시도에 실패 / 2 파이썬 못 찾음 / 3 `tag reset-worker` 실패 / 4 준비 문제(되돌리기·재시도 없이 즉시) |
| `start-workspace.ps1` | `-SkipBuild`, `-Python <경로>`(기본 저장소의 `.venv`). 모르는 인자는 아무것도 실행하지 않고 1 | `python -m research_desk web`의 종료 코드로 끝난다: 0 서버가 멈춤 / 4 시작 거절(로그인 없이 바깥에 열기, 잘못된 웹 설정 — `web`의 4) / 1 `WEB_PORT`가 포트가 아님(Ctrl+C면 그 중단 코드). 명령이 종료 코드 없이 끝나면 1. 파이썬 파일이 없거나(폴더도 아니어야 한다) 화면 의존성 설치·빌드가 실패하면 서버를 켜지 않고 예외로 1 |
| `run-prices.ps1` | `-Python <경로>`; 환경 변수 `RESEARCH_DESK_PY` | `prices update`를 돌리고, 그 종료 코드가 0일 때만 이어서 `flows update`를 돌린다. 주가가 0이 아니면 그 코드로 끝나고 수급은 건너뛴다(한 줄 `주가 갱신이 성공하지 못해 수급 갱신을 건너뜁니다. 건너뛴 날의 수급 자료는 다음 실행이 채웁니다.`). 주가가 0이면 `flows update`의 종료 코드다. 두 명령의 코드 뜻은 같다: 0 ok·partial / 1 failed·시작 거절·실행 중 오류 / 4 준비 문제(Ctrl+C면 그 중단 코드). 파이썬을 못 찾으면 아무 명령도 실행하지 않고 4(`run-batches.ps1`의 2와 다르다). 명령이 종료 코드 없이 끝나면 1 |
| `check-network.ps1` | `-SupabaseRef <프로젝트 ID>`(`https://<ID>.supabase.co`도 됨), `-PoolerHost <DB 풀러 주소>`, `-R2Endpoint https://<계정ID>.r2.cloudflarestorage.com` — 셋 다 비우면 그 줄은 `건너뜀`; `-OutFile <경로>`(결과를 UTF-8 파일로도 저장), `-TimeoutSec N`(대상 하나의 단계마다 기다리는 최대 초, 기본 8, 1~120), `-Proxy <호스트:포트>`(모든 HTTPS 대상을 이 프록시 경유로도 요청, 로그인 정보는 버린다), `-ExtraHttps <호스트[:포트],…>`, `-ExtraTcp <호스트:포트,…>` | 웹앱을 옮기기 전 회사 PC·네트워크 사전 점검. 설치하지 않고 비밀 값을 묻지 않는다. PC 환경(PowerShell 버전·제한 모드, 실행 정책, 윈도우, 관리자, 남은 공간, 긴 경로, git·python 3.11+·node·npm·docker), 프록시 설정(환경 변수·시스템·WinHTTP, 호스트:포트만), HTTPS 443(GitHub·PyPI·npm·Supabase·R2·Anthropic·OpenAI·텔레그램 웹 API: DNS → TCP → TLS → 인증서 발급자, 흔한 공인 기관이 아니면 `가로채기 의심`), 직접 연결(Supabase DB 풀러 5432·6543, 텔레그램 서버 3곳 443 — 서버가 실제로 대답하는지까지, 로그인 없음)을 한 표로 보여 주고, 판정은 `정상`/`막힘`/`가로채기 의심`/`건너뜀`/`정보`, 표 아래 "무엇을 뜻하나"에 해당하는 줄만 쉬운 말로. `-OutFile` 말고는 아무것도 쓰지 않는다. 보통 1분 안, 다 막힌 네트워크에서는 몇 분. 0 점검을 끝까지 마침(막힌 곳이 있어도 0 — 합격·불합격 검사가 아니라 조사) / 1 스크립트 자체 오류로 중간에 멈춤, 또는 `-OutFile`에 저장하지 못함 |

`run-batches.ps1`은 `tag run`의 종료 코드만 본다: 0이면 다음 배치, 4면 즉시 멈춤, 그 밖이면 같은 작업자 ID로 `tag reset-worker` 후 새 작업자 ID로 재시도. 종료 코드 0·1·4로 끝날 때 출력의 마지막 줄은 `Summary: success=<n> failed_attempts=<n>`이다(2·3은 오류 문구로 끝난다).
