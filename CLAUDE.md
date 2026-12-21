# Research Desk

한국 증권 리서치 PDF를 텔레그램 채널 하나에서 모으고(`collect`), LLM으로 리포트 종류·발행처·종목·분석 대상 여부를 붙이고(`tag`), 로컬 웹앱에서 기업별로 읽고·재무 분석하고·두 보고서를 비교하고·애매한 분류를 수동 검토하는(`web`) 개인 리서치 도구다. 여기에 매일 KIS에서 받는 주가 스냅샷(`prices update`)과 그 바로 뒤의 투자자별 수급(`flows update` — 그날 순매수가 그 종목의 최근 250거래일 중 몇 번째로 강했는지로 줄 세우는 수급 랭킹, 기업 화면 수급 탭), 1년에 한 번 사업보고서로 계산하는 유사 기업(`peers build` — 증권사 리포트가 없고 아직 덜 오른 비슷한 회사 찾기, 테마로 기업 찾기)이 붙어 있다. 윈도우 PC 한 대에서 한 사람이 쓰고, 웹앱은 기본으로 `127.0.0.1:8520`에서만 로그인 없이 열린다 — 로그인(`WEB_AUTH_USERS`)을 켜면 HTTPS 앞단 뒤에서 다른 기기에도 열 수 있고, 웹 서버만 컨테이너(Docker)로 돌릴 수도 있다(수집·분류·매일 갱신은 PC에 남는다). 리포트는 로컬 PDF 폴더(수십 GB)와 Supabase(클라우드 Postgres)의 `reports` 표에 수만 건 규모로 계속 쌓이고, 수집 → 분류 → 열람이 실제로 운영 중이다 — 운영 데이터를 깨지 않는 것이 첫째다. 파이썬은 `research_desk` 패키지 하나, 화면은 `frontend/`(React)다. 기능은 계속 늘어나며, 원칙은 "새 기능 = 새 폴더 하나 + 등록 한 줄"이다.

## 운영자

금융 현직자이고 개발자가 아니다. 보고와 질문은 쉬운 한국어로 하고, 전문 용어는 비유로 풀어 쓴다(예: 경쟁 조건 → "두 사람이 같은 줄을 동시에 잡으려다 꼬임"). 코드 세부보다 무엇이·왜·어떻게 돌아가는지를 먼저 말한다. 주된 관심은 "잘 돌고 있나 / 뭐가 문제인가 / 다음에 뭘 하면 되나"다. 커밋은 고친 것 하나에 하나씩 한다.

## 프로젝트 구조

```
telegram_report/
├── CLAUDE.md                        ← Claude Code가 읽는 이 안내 (AGENTS.md와 같은 내용)
├── AGENTS.md                        ← Codex가 읽는 이 안내 (CLAUDE.md와 같은 내용)
├── README.md                        ← 프로젝트 소개: 화면·기능·구조도·실행 요약 (포트폴리오용)
├── docs/
│   ├── setup.md                     ← 사람용 설치·명령 안내 (영문)
│   ├── images/                      ← README 화면 캡처
│   ├── architecture.md              ← 구성 요소와 데이터 흐름, 코드 칸 지도, 표 주인, 외부 의존
│   ├── business-rules.md            ← 분류 상태 전이, 분류·분석·비교·커버리지·검토 규칙, 리포트 수·주가·반응·후보·유사 기업·수급 순위·상태 줄 규칙, 종목표 버전, 값 집합
│   ├── security.md                  ← 로컬 전용 접근, 호스트·출처 제한, 비밀 값, PDF 경로 제한, 외부로 나가는 데이터
│   ├── standards.md                 ← 위반하면 실패하는 규칙: 커밋 검사, 칸 경계, 준비 실패, 종료 코드, 설정, 운영 값
│   ├── engineering-notes.md         ← 함정, 디버깅하지 말 무해한 경고, 반복 작업 점검표
│   ├── operations.md                ← 설치, 명령, 웹앱, 매일 주가·수급 갱신, 연 1회 유사 기업 계산, 운영 원칙(동시 처리 2·배치 10·백필·자동 처리 사건·겹쳐 돌리지 않기), 모니터링, 모델, 설정 목록, 마이그레이션
│   ├── contracts.md                 ← 화면이 쓰는 웹 API, 명령·스크립트의 인자·출력·종료 코드
│   ├── migration.md                 ← 다른 PC로 옮기는 순서: 접속 점검, 멈추기, DB 덤프, PDF 올리기, 꾸러미, 비밀 값, 예행연습, 새 PC 설치, 옛 PC 정리
│   ├── tracking/
│   │   ├── status.md                ← 끝난 것 / 남은 것
│   │   ├── decisions/               ← 되돌리기 어려운 선택과 그 이유 (index.md + 번호별 기록)
│   │   └── findings.md              ← 아직 못 푼 문제
│   ├── llm-models.md                ← 모델 비교 측정 기록
│   ├── superpowers/, *-2026-09-15.md, research-workspace.md, financial-details-implementation.md
│   │                                ← 날짜가 붙은 옛 설계·실험 기록. 이 PC에만 두고 git에는 올리지 않는다(.gitignore)
│   │                                  (옛 명령·경로가 그대로 있다 — 따라 하지 않는다)
│   └── stock_data/                  ← 종목표 CSV + 버전 정보 파일 (KRX_stocks_data.version.json)
├── research_desk/
│   ├── AGENTS.md                    ← 명령 입구(cli.py·__main__.py), 테스트 공통 준비, 구조 검사
│   ├── core/AGENTS.md               ← 설정·DB 연결·AI 호출·임베딩·KIS·MongoDB·PDF (업무 개념을 모르는 공용 설비)
│   ├── domain/AGENTS.md             ← 분류 체계 값, 분석 대상 규칙, 종목표와 버전
│   ├── collector/AGENTS.md          ← 텔레그램 → PDF + pending 행, 모은 PDF를 원격 보관소로 옮기고 맞춰 보기(pdfs audit·push·verify)
│   ├── tagger/AGENTS.md             ← pending → auto / review_needed (LangGraph 행 그래프)
│   ├── features/
│   │   ├── AGENTS.md                ← 기능 폴더 모양, 공개 창구(명령이 있는 기능의 창구 포함), 기능 사이 의존, 새 기능 붙이는 법
│   │   ├── companies/AGENTS.md      ← 기업 목록·관심 기업
│   │   ├── reports/AGENTS.md        ← 분류 끝난 리포트 조회(16열), 목록·PDF·분석 실행(다시 분석)·분석 결과 지우기 주소, 여러 종목 읽기·분류 진행 확인
│   │   ├── analysis/AGENTS.md       ← 리포트 1건 재무 분석(글자 없는 PDF는 쪽 그림으로), 결과 지우기, 바쁜 리포트 표시, report_summaries 표, 웹 AI 자리 2개
│   │   ├── compare/AGENTS.md        ← 두 보고서 비교
│   │   ├── coverage/AGENTS.md       ← 커버리지 집계, 종목별 증권사 리포트 수
│   │   ├── review/AGENTS.md         ← 수동 검토와 되돌리기
│   │   ├── prices/AGENTS.md         ← 매일 주가 스냅샷(prices update), 주가 표 세 개(1년치 수정 종가 이력 포함)와 주가 창구
│   │   ├── peers/AGENTS.md          ← 연 1회 유사도 계산(peers build·inspect), 유사 기업·테마 검색 주소, 유사 기업 표
│   │   ├── flows/AGENTS.md          ← 매일 수급 갱신(flows update), 수급 랭킹·기업 수급 주소, 수급 표 네 개와 DB 함수 두 개
│   │   └── freshness/AGENTS.md      ← 모든 화면 맨 위 상태 줄(자료 기준일)
│   ├── web/AGENTS.md                ← 웹 서버 조립, 공통 보안 장치, 기능 등록 목록
│   └── doctor/AGENTS.md             ← 설치 점검(doctor): 새 PC·컨테이너에 빠진 것을 보기만 함, 필요한 표·DB 함수 이름 목록
├── frontend/                        ← React 화면 (빌드 결과 frontend/dist를 웹 서버가 내줌. 유사 기업·테마 검색은 src/peers/, 수급 랭킹·수급 탭은 src/flows/, 상태 줄은 src/freshness/)
│   └── AGENTS.md                    ← 화면 파일 지도, 서버 문장·값 목록의 사본이 있는 곳, 보기 이름, 브라우저 저장 키, 확인 방법
├── migrations/                      ← DB 구조·데이터 변경 SQL (번호 순서, 수동 적용)
├── Dockerfile, compose.yaml, .dockerignore ← 웹 서버만 담는 컨테이너(화면 빌드 + 파이썬, 관리자 권한 없는 사용자). 키·세션·PDF는 이미지에 넣지 않는다(docs/operations.md "웹 서버 컨테이너")
├── scripts/                         ← run-batches.ps1(백필 반복 분류), start-workspace.ps1(웹앱 빌드·실행), run-prices.ps1(매일 주가 갱신, 성공하면 이어서 수급 갱신. 작업 스케줄러가 부름), check-network.ps1(새 PC·회사 네트워크가 무엇을 막는지 조사. 아무것도 설치하지 않음)
└── .githooks/                       ← 커밋·병합 커밋마다 전체 테스트
```

## 절대 규칙

1. **AI 동시 호출은 분류 2(백필 배치 10), 유사도 계산(`peers build`) 2이고, 둘을 겹쳐 돌리지 않는다.** 실제 병목이 분당 토큰 한도라서, 공급자 한도 확인과 LangSmith 토큰 추이 검증 없이 올리지 않는다.
2. **운영 데이터를 깨지 않는다.** DB 구조 변경은 `migrations/NNN_*.sql`로만 한다. 데이터를 직접 고칠 때는 바뀔 행을 먼저 백업하고 한 트랜잭션 안에서 바뀐 행 수를 확인한 뒤 커밋한다. 저장 버전 이름(`langgraph-tagger@2.0`, `llm-summary@1.0`)을 바꾸지 않고, 화면이 쓰는 웹 API 모양(주소·응답 키·상태 코드·문구)은 화면 코드를 함께 바꾸지 않고는 바꾸지 않는다. 이미 저장된 행의 종목표 표시(`KRX@…`)를 손으로 바꾸지 않는다 — 새 종목표 버전은 아래 5번의 `stocks set-version`으로만 생긴다.
3. **커밋마다 전체 테스트(구조 검사 포함)가 돈다. `--no-verify`로 건너뛰지 않고, 테스트를 지워서 통과시키지 않는다.** 칸 경계·표 주인 위반은 `research_desk/tests/test_architecture.py`가 막는다.
4. **키·서비스 키·DB 주소·로컬 파일 경로는 브라우저 응답에 넣지 않는다.** 비밀 값은 `.env`에만 두고 커밋하지 않는다. KIS 앱키·시크릿·토큰(실전 계좌 키)은 응답뿐 아니라 로그·명령 출력·오류 문장에도 넣지 않고, 같은 키를 쓰는 사용자의 다른 프로젝트(masterdb)의 `.env`와 저장소 루트의 `kis_devlp.yaml`(KIS 샘플 코드 설정 — 실전 키·계좌번호가 그대로 있다, git 무시)은 열지 않는다. 커밋은 파일 경로를 지정해서 올린다(`git add -A`·`git add .` 금지 — 커밋하면 안 되는 미추적 사용자 파일이 생길 수 있다).
5. **종목표 CSV를 바꾸면 `python -m research_desk stocks set-version --as-of <자료 기준일>`로 버전 정보 파일을 같이 고치고 한 커밋에 올린다.** 안 하면 분류 명령이 종료 코드 4로 멈춘다.

## 작업 전에 읽을 것

- 항상: `docs/standards.md`, `docs/engineering-notes.md`, 고칠 폴더의 `AGENTS.md`.
- **새 기능을 붙이기 전:** `research_desk/features/AGENTS.md`, `docs/architecture.md`의 코드 칸 지도와 표 주인, `docs/engineering-notes.md`의 "새 기능 붙이기" 점검표.
- **분류기(`research_desk/tagger`)나 백필을 건드리기 전:** `docs/operations.md`의 운영 원칙·자동 처리 사건 표, `docs/business-rules.md`의 상태 전이와 분류 규칙.
- **DB 쿼리·표·마이그레이션을 건드리기 전:** `docs/standards.md`의 표 주인 규칙과 데이터 규칙, `docs/engineering-notes.md`의 "운영 DB 데이터 고치기" 점검표와 Supabase REST의 1000행 한도 함정.
- **웹 주소나 응답을 건드리기 전:** `docs/contracts.md` — 화면이 그 모양에 그대로 의존한다.
- **화면(`frontend/`)을 건드리기 전:** `frontend/AGENTS.md`와 `docs/contracts.md` — 화면이 서버 문장을 글자 그대로 비교하는 자리와 서버 값 목록의 사본(제외 사유, 등급·반응 표기, 수급 주체 키·정렬·기간)이 있다.
- **분류 체계 값(리포트 종류·사유·발행처 종류)이나 종목표를 바꾸기 전:** `docs/business-rules.md`의 값 집합과 종목표 버전 — DB 제약과 LLM 응답 모양을 함께 바꿔야 한다.
- **발행처 사전(`research_desk/tagger/vocabulary/publishers.yaml`)을 고치기 전:** `docs/operations.md`의 "다시 분류 대기" — 사전 원문이 분류 AI 요청에 그대로 들어가므로 백필 중에는 고치지 않고, 고친 뒤 `tag requeue`로 해당 행을 다시 분류한다.
- **호스트·출처 검사, PDF 내주기, 비밀 값을 건드리기 전:** `docs/security.md`.
- **다른 PC·서버로 옮기거나 다른 사람에게 웹앱을 열기 전:** `docs/migration.md`(순서와 지킬 것 — 수집·분류·매일 갱신은 한 번에 한 PC에서만), `docs/security.md`의 "다른 기기에서 접속", `docs/operations.md`의 "설치 점검"·"원격 PDF 보관소로 옮기기"·"웹 서버 컨테이너".
- **`.ps1` 스크립트나 `.githooks/`를 고치기 전:** `docs/standards.md`의 스크립트 규칙(PowerShell 5.1, BOM, LF).
- **명령을 새로 붙이거나 기능 창구(`__init__.py`)에 이름을 더하기 전:** `docs/standards.md`의 "명령이 있는 기능의 창구", `research_desk/features/AGENTS.md`의 "새 기능 붙이기" 3 — 창구가 FastAPI를 부르면 모든 명령이 깨진다.
- **유사 기업 계산(`features/peers`)의 프롬프트·스키마·입력 조립·동의어표·등급을 건드리기 전:** `docs/business-rules.md`의 유사 기업·후보 규칙, `docs/standards.md`의 프로필 버전 규칙, `docs/engineering-notes.md`의 프로필 교체·임베딩·빌드 캐시 함정.
- **주가·수급·KIS(`features/prices`, `features/flows`, `research_desk/core/kis.py`)를 건드리기 전:** `docs/security.md`의 KIS 키, `docs/engineering-notes.md`의 KIS 접근 토큰·KIS 수급 함정.
- **수급 순위(`features/flows`)의 순위 규칙·DB 함수·채우기 계획을 건드리기 전:** `docs/business-rules.md`의 수급 순위, `docs/engineering-notes.md`의 DB 함수 대조·날 값 고정 함정, `migrations/009_investor_flows_price_history.sql`의 `rank_investor_flows` — PC 쪽 기준 계산(`logic.window_ranks`)과 같은 규칙이어야 하고, 한 번 매긴 순위는 다시 매겨지지 않는다.
- **`prices update`·`flows update`·`peers build`를 실제로 돌리기 전:** `docs/operations.md`의 "매일 주가·수급 갱신"·"유사 기업 계산"과 운영 원칙 6·7(분류 백필과 겹치지 않기, KIS 실행은 하루 한 시간대에 하나씩·masterdb의 KIS 수집과 겹치지 않기).
- **코드 주석의 `spec §N`을 만났을 때:** 저장소에 없는 설계서 두 개의 절 번호다. 번호가 겹치므로(§7, §13 등) 주석의 내용으로 가린다.
  - 구조 개편 설계서 — §2~§4(칸·경계·표 주인) → `docs/architecture.md`·`docs/standards.md`, §5(명령) → `docs/contracts.md`의 명령, §6(웹 API) → `docs/contracts.md`의 웹 API, §7(설정) → `docs/operations.md`의 설정 목록, §8(종목표 버전) → `docs/business-rules.md`의 종목표와 버전, §9(보존할 동작) → `docs/business-rules.md`, §10(의도한 변경) → `docs/tracking/decisions/`, §11(그대로 두는 것) → `docs/standards.md`의 데이터와 저장 값·운영 값, §12(커밋 검사)·§13(필수 검증) → `docs/standards.md`의 검증 관문과 각 폴더 `AGENTS.md`의 테스트 절.
  - 주가·유사 기업·상태 줄 설계서(주로 `features/prices`·`peers`·`freshness`, 리포트 수, 기능 창구 방식, 마이그레이션 008의 주석) — §4(사업보고서 원천)·§5(프로필)·§6(유사도·등급·목록·빌드)·§7(리포트 수)·§8(주가)·§9(반응)·§10(후보) → `docs/business-rules.md`, §11(명령)·§12(웹 API·화면) → `docs/contracts.md`, §13(명령이 있는 기능의 창구) → `docs/standards.md`·`docs/tracking/decisions/`, §14(저장) → `docs/architecture.md`의 표 주인과 `migrations/008_peers_prices_freshness.sql`, §15(남은 실제 데이터 단계) → `docs/tracking/status.md`, §16(설계 이유) → `docs/tracking/decisions/`.
  - 그 주석을 고칠 일이 생기면 이 문서 쪽 이름으로 바꾼다.

## 문제가 생겼을 때

바로 사용자에게 알릴 것:
- 운영 DB 데이터가 의도와 다르게 바뀌었거나 바뀔 위험이 있을 때(백업 없는 대량 UPDATE·DELETE, 이상한 상태로 바뀐 행).
- 반복 분류 스크립트가 종료 코드 1(한 배치가 3번 다 실패)이나 3(되돌리기 실패)으로 멈췄거나, 행이 `processing`에 묶여 백필이 진행되지 않을 때.
- `tag inspect`의 비율(신뢰도·`review_needed`·분석 대상 외)이 짧은 시간에 크게 흔들릴 때 — 백필을 먼저 멈춘다.
- 키·서비스 키·KIS 앱키·세션 파일이 로그·응답·커밋에 노출됐을 때.
- 유사도 계산(`peers build`)과 분류 백필이 겹쳐 돌았거나, 유사도 계산의 AI 비용이 사용자에게 보고한 어림을 넘어갈 때 — 빌드를 Ctrl+C로 멈춘다(빌드는 `failed`로 닫히고 만든 프로필은 남는다).
- 상태 줄이 빨간색인데 바로 고칠 수 없을 때(주가·수급 갱신이 계속 `failed`, 수집·분류가 멈춤) — 유사 기업 화면의 "리포트 없음·덜 오름" 후보 판정이 틀어지고, 빠진 날은 수급 순위가 영영 없다.
- 테스트나 구조 검사를 통과시킬 방법이 테스트 삭제·검사 우회밖에 없어 보일 때.

그 밖의 문제는 `docs/tracking/findings.md`에 "조건 → 증상, 영향, 지금 못 고치는 이유, 방법"으로 적는다.
