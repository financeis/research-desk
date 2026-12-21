# 다른 PC로 옮기기

이 도구를 다른 PC(예: 회사 PC)에서 그대로 쓰게 옮기는 순서다. 이삿짐으로 치면 **코드는 GitHub, DB는 Supabase, PDF는 원격 PDF 보관소**에 이미 있거나 올려 두고, 새 PC에서는 그것들을 "받아서 연결"만 한다. 옛 PC에서 새 PC로 직접 복사하는 것은 없다.

명령·설정의 자세한 뜻은 `docs/operations.md`, 다른 사람에게 여는 법은 `docs/security.md`의 "다른 기기에서 접속"을 본다.

**명령은 적힌 그대로 친다.** 모두 저장소 폴더(예: `telegram_report`) 안의 PowerShell 창에서 실행하고, 파이썬은 언제나 `.venv\Scripts\python.exe`로 부른다(그냥 `python`이라고 치면 다른 파이썬이 불려 "모듈이 없다"는 오류가 난다). `<…>` 자리는 자기 값으로 바꾼다.

## 무엇이 어디에 있나

| 짐 | 있는 곳 | 새 PC에서 받는 법 |
|---|---|---|
| 코드, 종목표 CSV, 마이그레이션 SQL, 문서 | GitHub 저장소 | `git clone` |
| DB(리포트 표, 주가·수급, 유사 기업, 분석 결과) | Supabase(클라우드) | `.env`에 접속 값만 넣는다. 옮길 것이 없다 |
| PDF 원본 | 원격 PDF 보관소(S3 호환 버킷, Cloudflare R2) | `.env`에 보관소 값을 넣으면 필요한 파일만 그때그때 받아 저장 폴더(캐시)에 둔다 |
| 비밀 값(`.env`) | 어디에도 올리지 않는다 | 새 PC에서 `.env.example`을 복사해 직접 채운다(5단계) |
| 텔레그램 세션 파일(`sessions/`) | 옮기지 않는다 | 새 PC에서 문자 인증으로 새로 만든다 |
| git에 없는 것(옛 설계 문서, 백업, DB 덤프, 사업보고서 MongoDB 덤프, 관심 기업 파일) | 인수인계 꾸러미(4단계) | 버킷의 `handover/`에서 받고, 받은 뒤 버킷에서 지운다 |

## 지킬 것

- **수집·분류·매일 갱신은 한 번에 한 PC에서만 돈다.** 두 PC가 같은 DB에 동시에 쓰면 같은 줄을 두 사람이 동시에 잡으려다 꼬인다. 새 PC에서 켜기 전에 옛 PC의 예약 작업을 끈다(1단계).
- **비밀 값은 git에도 버킷에도 넣지 않는다.** 꾸러미에도 넣지 않는다.
- **KIS 접근 토큰은 다시 받지 않는다.** 새 PC에서 주가·수급 갱신을 돌리기 전에 `docs/engineering-notes.md`의 KIS 접근 토큰 함정과 `docs/operations.md`의 운영 원칙 7을 읽는다. 회사 PC에 개인 실전 계좌 키를 둘지는 먼저 정한다(두지 않으면 주가·수급 갱신은 옮기지 않고, 웹앱의 주가·수급 칸은 마지막으로 받은 날에 멈춘다).
- **옛 PC는 새 PC가 며칠 무사히 돌 때까지 그대로 둔다**(8단계).

## 0단계 — 새 PC에서 맨 먼저: 접속 점검

아무것도 설치하기 전에 새 PC에서 `scripts/check-network.ps1`을 돌린다. 회사 망이 GitHub·PyPI·npm·Supabase·원격 보관소·AI·텔레그램을 막는지, 보안 장비가 암호화를 풀어 보는지를 표로 보여 준다. 비밀 값을 묻지 않고 아무것도 설치하지 않는다. GitHub 저장소 화면에서 이 파일 하나만 내려받아도 된다.

가장 간단하게는 값 없이 돌린다(값을 주지 않은 줄은 "건너뜀"으로 나온다):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File check-network.ps1 -OutFile .\network-report.txt
```

Supabase와 보관소까지 보려면 주소 세 개를 더 준다. 셋 다 비밀 값이 아니고, 아는 것만 넣으면 된다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File check-network.ps1 `
  -SupabaseRef <Supabase 프로젝트 ID> -PoolerHost <DB 풀러 주소> `
  -R2Endpoint https://<계정 ID>.r2.cloudflarestorage.com -OutFile .\network-report.txt
```

- Supabase 프로젝트 ID: Supabase 화면 주소나 `SUPABASE_URL`의 `https://<이 부분>.supabase.co`.
- DB 풀러 주소: Supabase 화면의 Connect 창에 나오는 `….pooler.supabase.com`.
- 보관소 주소: Cloudflare R2 화면의 계정 ID. 보관소를 아직 만들지 않았으면(3단계) 이 값은 빼고 돌린다.

결과 읽는 법:

| 막힌 곳 | 뜻 | 할 일 |
|---|---|---|
| GitHub·PyPI·npm | 코드와 패키지를 받을 수 없다 | IT에 열어 달라고 하거나, 사내 패키지 저장소 주소를 받는다 |
| Supabase HTTPS(443) | 웹앱·수집·분류 모두 DB에 못 닿는다 | 이게 막히면 옮길 수 없다. IT와 먼저 푼다 |
| Supabase 직접 연결(5432·6543) | `tag requeue`, `flows update`, 마이그레이션 확인, DB 덤프를 못 한다 | 웹앱만 쓸 거면 없어도 된다(`doctor --profile web`) |
| 원격 보관소 | PDF를 못 받는다 | IT에 열어 달라고 한다. 안 되면 PDF를 외장 디스크로 옮기고 보관소를 끈 채로 쓴다 |
| Anthropic·OpenAI | 분류·분석 AI 호출이 안 된다 | 열릴 때까지 분류·분석은 옛 PC에서만 |
| 텔레그램 | 수집이 안 된다 | 수집은 옛 PC(또는 집)에서 계속하고 새 PC는 열람만 |
| "가로채기 의심" | 회사 보안 장비가 암호화 연결을 풀어 본다 | 파이썬·git·npm에 회사 인증서를 등록해야 할 수 있다. IT에 인증서 파일과 방법을 묻는다 |

막힌 곳이 있으면 PDF를 올리기 전에 방식부터 다시 정한다.

## 1단계 — 옛 PC 멈추기

1. 작업 스케줄러의 예약 작업(`ResearchDesk-prices-update`)을 **사용 안 함**으로 바꾼다(지우지 않는다).
2. 묶인 일이 없는지 본다(웹앱을 끄기 전에):
   - `.venv\Scripts\python.exe -m research_desk tag inspect` — `processing`이 0이어야 한다. 0이 아니면 분류가 돌고 있거나 멈춘 행이 있다(`docs/operations.md`의 운영 원칙 4).
   - `.venv\Scripts\python.exe -m research_desk peers inspect` — `builds`에 `running`이 없어야 한다.
   - 주가·수급 갱신이 지금 돌고 있지 않아야 한다(예약 시각 18:30부터 한 시간쯤은 피한다).
3. 돌고 있는 수집·분류(`run-batches.ps1`) 창과 웹앱 창을 끝낸다.

## 2단계 — DB 안전망 덤프

DB는 이미 클라우드에 있어 옮길 것이 없다. 다만 무료 Supabase에는 자동 백업이 없으므로, 옮기기 전에 통째 파일 하나를 떠 둔다.

- 도구는 Supabase와 같은 주 버전의 `pg_dump`(PostgreSQL 17)다. 따로 설치하지 않고 Docker의 `pgvector/pgvector:pg17` 그림에 든 것을 쓴다.
- 연결은 세션 방식이다: 풀러 주소의 **5432** 포트(`.env`의 `SUPABASE_DB_URL`이 6543이어도 덤프는 5432로 뜬다), 사용자는 `postgres.<프로젝트 ID>`.
- **비밀번호를 명령 줄에 직접 치지 않는다**(PowerShell 명령 기록 파일에 그대로 남는다). 아래처럼 물어서 받는다.

```powershell
$pw = Read-Host "DB 비밀번호" -AsSecureString
$env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
docker run --rm -e PGPASSWORD -v "${PWD}\backups\migration:/out" pgvector/pgvector:pg17 `
  pg_dump -h <DB 풀러 주소> -p 5432 -U postgres.<프로젝트 ID> -d postgres `
  --schema=public --format=custom --no-owner --file /out/research_desk_<날짜>.dump
Remove-Item Env:PGPASSWORD
```

- **권한을 빼는 옵션(`--no-privileges`)은 쓰지 않는다** — DB 함수의 실행 권한이 덤프에 들어 있어야 한다.
- **되살려 보지 않은 백업은 백업이 아니다.** 임시 PostgreSQL(같은 `pgvector/pgvector:pg17` 컨테이너)에 `extensions` 스키마, `vector`·`pgcrypto`·`uuid-ossp` 확장, Supabase 역할(`anon`·`authenticated`·`service_role`)을 먼저 만들고 `public` 스키마를 비운 뒤 `pg_restore`로 되살린다. 그다음 표마다 행 수, DB 함수, RLS, 함수 실행 권한이 운영과 같은지 맞춰 본다. 임시 컨테이너는 끝나면 지운다.
- 덤프에는 비밀 값이 없지만 리포트 목록과 주가·수급이 통째로 들어 있다. 공개된 곳에 두지 않는다.

DB 크기가 무료 한도(500MB)에 가까워지는지는 `docs/tracking/findings.md`에 적어 두었다.

## 3단계 — PDF를 원격 보관소로

`docs/operations.md`의 "원격 PDF 보관소로 옮기기"를 그대로 따른다. 요약:

1. 보관소 만들기: Cloudflare R2에 **공개 접근이 꺼진** 버킷 하나, 그 버킷에만 묶인 "Object Read & Write" API 토큰 하나.
2. `.env`에 다섯 줄을 넣는다: `STORAGE_REMOTE=s3`, `STORAGE_S3_ENDPOINT`, `STORAGE_S3_BUCKET`, `STORAGE_S3_ACCESS_KEY_ID`, `STORAGE_S3_SECRET_ACCESS_KEY`. **`STORAGE_REMOTE=s3`이 없으면 `pdfs push`·`pdfs verify`는 종료 코드 4로 시작하지 않는다.** 1단계에서 수집을 멈췄으므로 이 줄을 넣어도 다른 일이 따라 돌지 않는다(넣은 뒤 이 PC에서 수집을 돌리면 새 PDF는 수집기가 스스로 올린다).
3. `.venv\Scripts\python.exe -m research_desk pdfs audit --hash` — DB의 모든 행에 파일이 있고 크기·내용 지문이 같은지. `problem_total`이 0이어야 한다.
4. `.venv\Scripts\python.exe -m research_desk pdfs push` — 전부 올린다(수십 GB면 몇 시간). 끊기거나 1로 끝나면 같은 명령을 다시 돌린다(올라간 것은 건너뛴다).
5. `.venv\Scripts\python.exe -m research_desk pdfs verify --sample 200` — 전수 대조(있음·크기·내용 지문)와 표본 내려받기. `problem_total`이 0이어야 한다.

셋 다 0이어야 다음으로 간다.

## 4단계 — git에 없는 것 꾸러미

git이 나르지 않는 것 가운데 **비밀 값이 아닌 것**만 zip 파일 하나로 묶어 버킷의 `handover/` 아래에 둔다. 이 일을 하는 명령은 없다 — Cloudflare 화면에서 손으로 올리고, 받고, 지운다.

- 넣는 것: 날짜가 붙은 옛 설계·실험 문서(`docs/superpowers/` 등 `.gitignore`의 문서), `backups/`(다시 분류 백업, 2단계의 DB 덤프와 대조 결과), 사업보고서 MongoDB 덤프(`FS` DB — 유사 기업 계산의 원천), 새 종목표 파일, 관심 기업 파일(`%USERPROFILE%\.review_viewer\favorites.json`), 설계 검토 기록.
- **넣지 않는 것:** `.env`, `.env.old-backup`, `kis_devlp.yaml`, `sessions/`, KIS 토큰 파일, PDF(3단계에서 이미 올렸다).
- 묶기 전에 넣을 파일들에서 비밀 값 흔적(키 이름 뒤의 값, `eyJ`로 시작하는 긴 문자열, `postgresql://…:…@`)을 검색한다. 하나라도 나오면 묶지 않는다.
- zip 안에 파일별 SHA-256 목록을 같이 넣고, zip 자체의 SHA-256을 적어 둔다.
- **올리기:** Cloudflare 화면 → R2 → 버킷 → `handover/` 폴더에 zip을 올린다. 화면으로 올릴 수 있는 파일은 하나에 300MB까지다(넘으면 덤프를 따로 나눠 올린다).
- **받기(새 PC):** 같은 화면에서 zip을 내려받아 SHA-256이 적어 둔 값과 같은지 본다: `Get-FileHash <zip 파일> -Algorithm SHA256`.
- **지우기:** 받은 뒤 같은 화면에서 `handover/` 아래를 지우고 0개인지 확인한다.

## 5단계 — 비밀 값

- `.env`는 새 PC에서 `copy .env.example .env`로 만들고 값을 직접 채운다. 옮기는 방법은 비밀번호 관리자나 직접 입력이다. 메신저·메일·채팅에 붙이지 않는다.
- **새 PC용으로 따로 발급해도 옛 PC가 계속 도는 것**(지금 새로 발급하는 편이 안전하다): AI 키(Anthropic·OpenAI — 키를 하나 더 만든다), 원격 보관소 토큰(같은 버킷에 토큰을 하나 더 만든다).
- **바꾸면 옛 PC가 바로 멈추는 것**(8단계 전에는 바꾸지 않는다): Supabase 서비스 키와 DB 비밀번호. 새 PC에는 같은 값을 넣고, 옛 PC를 정리할 때(8단계) 바꾼다. 그 전에 바꾸면 되돌아갈 길이 끊긴다.
- 텔레그램: 세션 파일을 옮기지 않는다. 새 PC에서 첫 `collect`가 전화번호와 문자 인증 코드를 묻는다. API ID·해시는 같은 값을 쓴다.
- KIS: "지킬 것"의 세 번째 줄.
- 원격 보관소를 쓰는 PC의 `.env`에는 `STORAGE_REMOTE=s3`과 보관소 값 네 개가 있어야 한다.

## 6단계 — 예행연습 (옛 PC에서, 새 PC인 척)

옮기기 전에 옛 PC에서 "아무것도 없는 새 PC"를 흉내 내 본다. 운영 DB를 바꾸지 않는다.

1. 다른 빈 폴더에 `git clone`하고, 7단계의 설치 명령(가상 환경, 패키지, 화면 빌드)을 그대로 한다.
2. 그 폴더에 원래 폴더의 `.env`를 복사하고, 복사본에서 세 줄을 바꾼다(없으면 더한다). 이렇게 해야 빈 저장 폴더에서 시작하고, 진짜 관심 기업 파일을 건드리지 않는다.
   ```
   STORAGE_REMOTE=s3
   STORAGE_BASE_DIR=./reports-rehearsal
   FAVORITES_PATH=./favorites-rehearsal.json
   ```
   그리고 빈 저장 폴더를 만든다: `mkdir reports-rehearsal` (없으면 `doctor`의 PDF 보관소 줄이 "문제"로 나온다).
3. `.venv\Scripts\python.exe -m pytest` (전체 테스트), `.venv\Scripts\python.exe -m research_desk doctor`, `.venv\Scripts\python.exe -m research_desk pdfs verify --sample 20`.
4. 웹앱을 켜고(`.venv\Scripts\python.exe -m research_desk web`) 리포트 PDF 하나를 연다 — 빈 `reports-rehearsal` 폴더에 그 파일이 받아져야 한다. 검토 승인·분석 실행 같은 쓰기는 누르지 않는다.
5. 분류는 저장하지 않는 시험으로만: `.venv\Scripts\python.exe -m research_desk tag run --batch-size 2 --dry-run`.
6. 끝나면 예행연습 폴더를 통째로 지운다(그 안에 `.env` 복사본이 있다).

## 7단계 — 새 PC 설치

0단계가 통과한 뒤에 한다. 먼저 git, 파이썬 3.11, Node.js 22.12 이상(또는 20.19 이상)을 깐다. `git checkout` 줄은 원격 보관소·로그인·`doctor`가 든 작업 갈래가 아직 `master`에 합쳐지지 않은 동안에만 필요하다(`docs/tracking/status.md`의 "지금 하는 일"에 적혀 있다). 합쳐진 뒤에는 그 줄을 뺀다.

```powershell
git clone <저장소 주소> telegram_report
cd telegram_report
git checkout feat/portable-deploy                                # 이 작업이 master에 합쳐지기 전에만(아래 설명)
python -m venv .venv                                            # 파이썬 3.11(시험한 버전)
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints.txt   # 시험한 것과 같은 버전으로
git config core.hooksPath .githooks                             # 커밋 검사 켜기
copy .env.example .env                                          # 값 채우기(5단계)
mkdir reports                                                   # PDF 저장 폴더(보관소의 캐시). STORAGE_BASE_DIR를 바꿨으면 그 폴더
npm --prefix frontend ci                                        # Node.js 22.12 이상(또는 20.19 이상)
npm --prefix frontend run build
.venv\Scripts\python.exe -m research_desk doctor                # 빠진 것 알려 줌. 웹앱만 쓸 PC면 --profile web
```

`doctor`가 필수 항목을 모두 정상으로 보이면(항목별 뜻은 `docs/operations.md`의 "설치 점검"):

1. **웹앱.** `powershell -File scripts\start-workspace.ps1 -SkipBuild`. 화면이 뜨고 리포트 PDF가 열리는지 본다(처음 여는 PDF는 보관소에서 받아 오느라 한 박자 늦다).
2. **수집.** `.venv\Scripts\python.exe -m research_desk collect --dry-run`으로 텔레그램 로그인(문자 인증)과 채널 읽기를 확인한 뒤 `.venv\Scripts\python.exe -m research_desk collect`. **이 시점부터 수집은 새 PC에서만 돌린다.**
3. **분류.** `.venv\Scripts\python.exe -m research_desk tag run --batch-size 2 --dry-run`으로 AI 키와 PDF 읽기를 확인한 뒤, `docs/operations.md`의 운영 원칙대로 백필을 돌린다. 대기 줄에 남은 행의 처리 조건은 `docs/tracking/status.md`의 "남은 것"을 먼저 읽는다.
4. **매일 주가·수급 갱신.** 옮기기로 정했을 때만: `docs/operations.md`의 "매일 주가·수급 갱신"대로 예약 작업을 새로 등록한다. 옛 PC의 예약 작업이 꺼져 있는지 다시 본다.
5. **사업보고서 MongoDB**(유사 기업을 다시 계산할 때만): 꾸러미의 덤프를 `mongorestore --gzip --archive=<파일>`로 되살린다.
6. **관심 기업.** 꾸러미의 `favorites.json`을 `%USERPROFILE%\.review_viewer\`에 둔다(다른 곳에 두려면 `FAVORITES_PATH`).

같은 부서 사람들이 쓰게 열 때는 `docs/security.md`의 "다른 기기에서 접속"을 따른다: 사용자마다 로그인 항목을 만들고, HTTPS 주소 뒤에서만 연다. 로그인 없이 바깥에 여는 설정이면 서버가 아예 켜지지 않는다. 웹 서버만 컨테이너로 돌리는 법은 `docs/operations.md`의 "웹 서버 컨테이너 (Docker)"에 있다.

## 8단계 — 되돌아갈 길과 옛 PC 정리

새 PC가 며칠 무사히 돌 때까지 옛 PC의 저장소 폴더와 `reports/`를 **지우지 않는다.** 문제가 생기면 새 PC의 수집·분류·예약 작업을 끄고 옛 PC의 것을 다시 켜면 예전 상태다(DB와 보관소는 두 PC가 같은 것을 본다).

무사히 돈 뒤 옛 PC 정리:

- [ ] 예약 작업을 지운다(그때까지는 "사용 안 함").
- [ ] 버킷의 `handover/`가 비었는지 다시 본다.
- [ ] 옛 PC가 쓰던 키를 없앤다: 옛 AI 키와 옛 보관소 토큰을 폐기하고, Supabase 서비스 키와 DB 비밀번호를 바꾼 뒤 새 값을 새 PC의 `.env`에 넣는다(바꾸는 순간 옛 PC는 DB에 닿지 못한다).
- [ ] 옛 PC의 `.env`, `.env.old-backup`, `kis_devlp.yaml`, `sessions/`를 지운다. 텔레그램 앱의 "기기" 목록에서 옛 세션을 끊는다.
- [ ] `reports/`(수십 GB)를 지우기 전에 옛 PC에서 `.venv\Scripts\python.exe -m research_desk pdfs verify --sample 200`을 한 번 더 돌린다 — 지우고 나면 원본은 보관소뿐이다.
