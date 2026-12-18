# 로그인 · 회원가입 · 페이지별 댓글

헤더의 API 키는 `/api.html`, 서버 대여는 `/servers.html`, 관리자는 `/admin.html`에서 사용합니다.
기존 `/services.html`은 두 전용 페이지로 안내합니다. 메인 링크 목록에는 서비스 카드를 넣지 않습니다.

## 온라인 보드게임

`games.html`은 기존 Flask와 SQLite를 사용합니다. 방과 대국 결과는 같은 DB에 저장되며,
마지막 대국 활동 후 7일 동안 방을 다시 열 수 있습니다. 공개 방만 로비에 표시됩니다.
익명 참가자의 브라우저에는 대국 좌석 복구용 쿠키를 둡니다. 서버에는 쿠키의 해시만 저장합니다.

서버의 `app` 디렉터리에 `online_games.py`와 `game-engine.mjs`를 설치합니다. 규칙 엔진은
`site`의 `board-rules.js`, `chess-rules-1-4-0.js`와 Node.js 24 LTS를 사용합니다.
운영 서버는 공식 배포본을 확인해 설치한 `/srv/files/app/runtime/node`를 사용합니다.
로컬에서는 PATH의 Node.js를 사용합니다. `python -m unittest test_online_games`로
공개·비공개 방, 동시 요청의 버전 충돌, 좌석 권한, 승리선, 계가, 재대국을 확인합니다.

## Google·GitHub 로그인 공개 설정과 개인정보 요청

공개 OAuth 콘솔에 입력할 앱 설명, 홈페이지·정책 URL, 지원 연락처, 승인 도메인, 콜백과
브랜드 인증 절차는 [`docs/oauth-production-checklist.md`](../docs/oauth-production-checklist.md)에 적었습니다.
Google은 `openid email profile`, GitHub는 `read:user user:email`만 요청합니다.
Google Cloud의 브랜딩 검증·게시 상태는 코드 배포와 별도로 콘솔에서 확인해야 합니다.

회원은 `/support.html`에서 자신의 데이터 열람·삭제 **요청**을 접수할 수 있습니다.
`POST /api/privacy-requests`는 `{ "kind": "export" | "delete", "message": "..." }`를 받으며,
`GET /api/privacy-requests`는 본인의 요청 상태만 반환합니다. 처리 자체는 자동으로 하지 않습니다.
운영자는 `GET /api/admin/privacy-requests`에서 요청을 보고,
`POST /api/admin/privacy-requests/<요청ID>/review`로 실제 처리 진행 상황을 기록합니다.
`completed`는 실제 열람 자료 제공 또는 삭제 처리가 끝난 뒤에만 지정해야 합니다.
모든 쓰기 요청은 기존 세션·Origin·CSRF 검사를 통과해야 합니다.

## 프로그램별 다운로드 API 키

사이트의 `/downloads/<파일명>`은 이메일 인증과 회원가입을 마친 회원의 세션을 확인합니다. 단, `RandomBackspace-Setup.cmd`와 `random-password-backspace-f64bdb1.zip` 두 파일만 비회원도 받을 수 있습니다. 비회원 요청은 주소 기반 해시로 시간당 60회 제한을 유지하며 회원 다운로드 감사 테이블에는 기록하지 않습니다. 프로그램별 API의 인증·권한은 그대로 유지합니다. 외부 프로그램은
`Authorization: Bearer ...` 헤더로 프로그램별 API를 호출합니다. 키는 발급 직후 한 번만
표시하며 DB에는 SHA-256 해시만 저장합니다. 한 키는 한 프로그램의 파일에만 접근하고,
7·30·90일 만료, 폐기, 마지막 사용·사용 횟수를 지원합니다. 활성 키는 회원당 5개입니다.

```sh
curl --fail --output package.zip \
  --header 'Authorization: Bearer YOUR_PROGRAM_KEY' \
  https://habang222.pro/api/v1/programs/lecture-alarm/download
```

`GET /api/v1/programs/<program>`은 파일명·크기·SHA-256을 반환하고,
`GET /api/v1/programs/<program>/files/<filename>`은 특정 파일을 전송합니다.
프로그램 ID는 `photo-sorter`, `mglogwh`, `lecture-alarm`, `random-backspace`입니다.
키당 API는 분당 60회, 실제 다운로드는 시간당 60회입니다. URL 쿼리의 키는 받지 않습니다.
Windows 설치 도우미도 프로그램 키를 안전 입력으로 받아 서버 API에서 후속 파일을 받습니다.

APK는 웹 디렉터리 밖의 `/srv/files/artifacts/PhotoSorter.apk`에서 제공합니다.
`fetch_artifacts.py`는 기존 서버의 파일을 SHA-256으로 확인합니다. 새 서버에서는
APK를 비공개 경로로 직접 전송한 뒤 `python3 fetch_artifacts.py --source /안전한/원본/PhotoSorter.apk`
로 같은 고정 SHA-256을 확인해 준비합니다. 공개 GitHub Release에서 가져오지 않습니다.
다른 배포 파일은 서버 전용 `site/downloads`에 있습니다. `download_catalog.py`의 명시적 허용
목록 외 파일과 manifest 자체는 공개 HTTP로 제공하지 않습니다. 과거 Release의 APK 첨부 8개를
삭제하고 공개 브랜치의 `downloads/` 기록도 재작성했지만, GitHub가 예전 커밋 SHA의 직접 URL을
여전히 제공할 수 있습니다. 공개 저장소만으로 과거 복제본의 접근까지 회수할 수는 없습니다.

## 승인 후 자동 컨테이너 대여

미승인 회원은 신청 후 관리자의 개별 승인을 기다립니다. 자동 승인 계정은 신청 즉시
생성 대기열에 들어갑니다. 관리자가 계정을 승인하면 기존 대기 신청도 함께 생성합니다.
`ADMIN_USER_IDS`로 지정한 운영자만 승인·거절·계정 정책·전체 대여를 관리합니다.
API 키에는 관리자나 컨테이너 제어 권한이 없습니다.

별도 Linux 계정 `habang-rentals`가 rootless Podman 워커를 실행합니다. 웹 앱에는
Podman 소켓이나 root 권한을 주지 않습니다. 두 서비스가 DB를 공유하기 위해 `habang-data`
그룹과 데이터 디렉터리 2770, DB 660, UMask 0007을 사용합니다. OAuth 환경 파일은 계속 600입니다.

컨테이너는 0.5 CPU, 384MB RAM, swap 추가 사용 금지, PID 64개, 임시 홈 128MB,
임시 /tmp 32MB, 읽기 전용 루트, 축소한 capability, no-new-privileges로 실행합니다.
기간은 최초 정상 생성부터 24시간이며 회원당 1개, 전체 기본 2개입니다. 홈 파일은
중지·재시작 때 초기화되므로 지속 저장 VPS로 설명하지 않습니다. Python·Git·curl과 SSH/SFTP가
있고 접속 사용자는 `tenant`입니다. 개인키는 받지 않고 SSH 공개키만 받습니다.
SSH 호스트 키는 재시작 때 유지하며, 종료 시 제거합니다.

SSH는 Tailscale IP에만 23000~23019 범위에서 바인딩합니다. 방문자는 Tailscale에 연결되어
있어야 실제 SSH/SFTP에 접속할 수 있습니다. 웹 신청과 API는 일반 공개 HTTPS에서 동작합니다.
대여 컨테이너의 원격 데스크톱은 Openbox/noVNC를 컨테이너 내부
`127.0.0.1:6080`에만 띄웁니다. 해당 대여의 SSH 개인키로
`ssh -L 127.0.0.1:6080:127.0.0.1:6080 -N -p <대여포트> tenant@100.110.205.65`
터널을 열고 브라우저에서
`http://127.0.0.1:6080/vnc.html?autoconnect=1`에 접속합니다.
호스트의 데스크톱과 VNC 포트는 공개하지 않습니다.
별도 승인하는 Kali 호스트 RDP와 Kali 컨테이너 선택지의 설치·권한·회수 절차는
[HOST_DESKTOP.md](HOST_DESKTOP.md)에 있습니다. 호스트 RDP는 루프백 SSH 터널로 접속합니다.
호스트의 `habang-rental-egress.service`는 대여 UID의 사설망·Tailnet 신규
outbound 연결을 막습니다. 워커 서비스는 이 방화벽 서비스에 의존해야 합니다.
컨테이너는 호스트 커널을 공유하므로 별도 가상머신과 같은 격리로 설명하지 않습니다.

워커는 DB 작업을 임대 시간과 함께 원자적으로 가져오며, 컨테이너 이름·관리 label을
대조해 재처리 때 다른 컨테이너를 삭제하지 않습니다. 생성 실패는 `failed`로 표시하고,
가짜 접속 정보를 보여주지 않습니다. 만료 시 자동 종료하고, 시작·중지·재시작·종료를 지원합니다.
관리 작업은 `admin_events`, 다운로드는 `download_events`에 기록합니다.

```sh
sudo systemctl status habang habang-tunnel habang-rentals
sudo journalctl -u habang-rentals -n 80 --no-pager
```

rootless 실행 환경의 HOME, XDG_RUNTIME_DIR, DBUS_SESSION_BUS_ADDRESS, DATABASE,
RENTAL_IMAGE 등을 `rental-worker.env`에 설정합니다. `habang-rentals.service.example`을
참고하세요. 워커는 uid/gid 매핑을 위한 newuidmap/newgidmap이 필요하므로 워커 서비스에
NoNewPrivileges를 강제하지 않습니다. 컨테이너 안에는 no-new-privileges를 적용합니다.
앱 서비스는 기존 NoNewPrivileges 보호를 유지합니다.

검증은 `python -m unittest -q test_app.py test_portal.py`로 실행합니다. 실제 호스트에서는
별도 임시 DB·임시 SSH 키로 컨테이너 생성, 공개키 로그인, cgroup 자원 값, 임시 파일 초기화,
호스트 키 유지, 종료 후 제거를 검증했습니다. 운영 회원의 대여를 테스트용으로 만들지 않았습니다.

실제 런타임 검증은 셸에서만 실행하지 않고 워커와 동일한 systemd 서비스 조건에서도
실행합니다. system 서비스에서 rootless 사용자 cgroup으로 `podman exec`를 실행하면
권한 오류가 날 수 있으므로 SSH 호스트 지문은 워커가 소유한 공개키 파일을 호스트의
`ssh-keygen`으로 읽습니다. SSH 배너 확인과 실제 공개키 로그인 검증은 유지합니다.
아래 검증은 임시 DB·임시 SSH 키를 사용하고 생성한 테스트 컨테이너를 종료·제거합니다.
운영 컨테이너 한도에 여유가 있고 테스트용 SSH 포트가 비어 있을 때 실행합니다.

```sh
sudo systemd-run --unit=habang-rental-qa --wait --pipe --collect \
  --property=User=habang-rentals --property=Group=habang-rentals \
  --property=SupplementaryGroups=habang-data \
  --property=WorkingDirectory=/srv/files/app \
  --property=EnvironmentFile=/srv/files/config/rental-worker.env \
  --property=Delegate=yes --property=NoNewPrivileges=false --property=UMask=0007 \
  /srv/files/venv/bin/python /srv/files/app/verify_rental_runtime.py
```

기존 정적 HTML을 Flask 앱에서 함께 제공합니다. SQLite DB는 웹 파일 밖에 저장합니다.
모든 HTML 페이지에 `community.js`와 `community.css`가 연결되어 있습니다.
댓글은 페이지 경로별로 분리되며 `/`와 `/index.html`은 같은 댓글을 사용합니다.

## 실행

운영 DB는 영구 ext4 디스크의 `/srv/files/data/community.sqlite3`에 둡니다.
`backup_database.py`는 SQLite online backup API로 WAL을 포함한 일관된
스냅샷을 `/srv/files/backups/scheduled`에 만들고 임시 복구 파일의 무결성을
검증합니다. `habang-db-backup.timer`는 6시간 간격으로 실행하며 30일 보관하되
최근 7개는 유지합니다. `habang.service.d/db-integrity.conf`는 DB가 없거나
손상됐을 때 웹 서비스를 시작하지 않도록 합니다. 스냅샷도 같은 디스크에 있으므로
디스크 고장 대비에는 별도 저장소의 암호화된 복사본이 필요합니다.

Python 3.11 이상이 필요합니다. 서버에서 다음 구조로 배치합니다.

```text
/srv/files/site/    기존 HTML, CSS, JS, images, downloads
/srv/files/app/     app.py, requirements.txt
/srv/files/config/  community.env (권한 600)
/srv/files/data/    community.sqlite3, WAL (권한 700)
/srv/files/venv/    Python 가상환경
```

`.env.example`을 참고해 `community.env`를 작성합니다. 비밀번호, OAuth Secret,
SECRET_KEY, DB 파일은 Git에 올리지 않습니다. `BASE_URL`은 브라우저에서 사용하는
정확한 주소여야 하며 끝의 `/`는 생략합니다. 공개 서비스는 HTTPS를 사용합니다.
`SECRET_KEY`는 최소 32자 이상의 무작위 값입니다.

```sh
python3 -m venv /srv/files/venv
/srv/files/venv/bin/pip install -r /srv/files/app/requirements.txt
sudo install -m 644 habang.service /etc/systemd/system/habang.service
sudo systemctl daemon-reload
sudo systemctl enable --now habang
```

`habang.service`는 localhost:8080에서 실행합니다. Nginx 또는 HTTPS 터널에서
이 포트로 프록시합니다. 서비스 설정의 `User`, `Group`, 경로는 설치에 맞춰 조정합니다.
전체 저장소를 정적 웹 서버의 공개 디렉터리로 서비스하지 마세요.
앱의 정적 파일 경로는 명시적으로 허용된 웹 파일만 제공합니다.

로컬 시험은 `SECRET_KEY`와 `BASE_URL=http://127.0.0.1:8080`을 설정한 뒤
`python app.py`로 실행합니다. 프록시 뒤에서도 요청 Origin은 BASE_URL과 같아야 합니다.
`TRUST_PROXY=1`이면 loopback에서 접속하는 프록시의 X-Forwarded-For 마지막 주소를
방문자 IP로 사용합니다. Nginx/Tailscale Serve/Cloudflare Tunnel처럼 실제 방문자 IP를
기록하는 로컬 프록시에서만 사용하고, 앱은 계속 localhost에 바인딩합니다.
다른 주소에서 직접 연결한 요청의 전달 헤더는 신뢰하지 않습니다.

## Google / GitHub OAuth 앱 등록

OAuth API는 사이트 운영자 계정으로 등록한 Client ID와 Client Secret이 필요합니다.
값이 비어 있는 제공자는 UI에서 준비 중으로 표시됩니다. Google 또는 GitHub에서 검증된
이메일을 확인한 다음 사이트의 별도 회원가입에서 해당 이메일을 아이디로 사용하고 비밀번호,
닉네임, 이름을 등록합니다. OAuth 인증만으로는 다운로드, API 키, 대여, 관리자 기능을 사용할
수 없습니다. 기존 비밀번호 계정은 로그인한 상태에서 같은 이메일의 Google/GitHub 인증을
진행하면 기존 회원 ID와 댓글을 유지하면서 인증을 완료할 수 있습니다. 연결 시작은
CSRF 검사를 받는 `POST /api/auth/link/<provider>`에서 발급한 10분짜리 의도가 필요하며,
비밀번호 로그인도 최근 10분 안에 이루어져야 합니다. 이메일만 일치하는 다른 계정은
자동으로 합치지 않습니다. 이전 소셜 계정이 이메일·비밀번호·키·대여·자동 승인 권한 없이
생긴 계정이고 해당 제공자 신원만 가진 경우, 두 인증을 완료하면 그 계정의 댓글을 기존
이메일 계정으로 옮기고 소셜 신원을 연결합니다. 이전 계정 행은 감사 기록 보존을 위해
남고, 이전 계정의 세션은 폐기됩니다. 이전 소셜 계정의 ID가 `ADMIN_USER_IDS`에 있던
경우 운영자는 환경 설정에 연결 후 유지할 이메일 계정 ID를 추가해야 관리자 기능을
계속 사용할 수 있습니다. 이 설정 변경은 자동으로 처리하지 않습니다.

Google Cloud Console의 Google Auth Platform에서 외부 사용자를 위한 앱과 웹 애플리케이션
클라이언트를 만듭니다. 범위는 `openid email profile`입니다.
승인된 리디렉션 URI에 **공개 BASE_URL + `/auth/google/callback`** 을 등록합니다.
시험 모드라면 허용할 테스트 사용자를 추가하고, 공개할 때 게시 상태를 확인합니다.

GitHub Settings → Developer settings → OAuth Apps → New OAuth App에서
Homepage URL은 BASE_URL, Authorization callback URL은
**BASE_URL + `/auth/github/callback`** 으로 등록합니다.
필요 범위는 `read:user user:email`이며 저장소 접근 권한은 요청하지 않습니다.

발급한 값은 서버의 `community.env`에 다음 이름으로 넣고 서비스를 재시작합니다.

```text
GOOGLE_CLIENT_ID
GOOGLE_CLIENT_SECRET
GITHUB_CLIENT_ID
GITHUB_CLIENT_SECRET
```

SMTP 메일 발송 설정이 없다면 이메일 코드 가입은 비활성화됩니다. 필요하면
`SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`(`starttls` 또는 `ssl`), `SMTP_FROM`,
선택적으로 `SMTP_USER`와 `SMTP_PASSWORD`를 환경 파일에 설정합니다. 이메일 코드는
8자리, 유효기간 10분, 최대 5회 입력입니다. 코드 원문은 응답이나 DB에 저장하지 않습니다.
메일 서비스가 없어도 Google/GitHub를 통한 이메일 확인과 별도 가입은 사용할 수 있습니다.

소셜 로그인은 제공자별 고유 사용자 ID로 식별하고 Authlib의 OAuth state, PKCE,
Google ID 토큰 서명·issuer·audience·nonce 검증을 사용합니다.
GitHub는 기본 이메일이 `verified=true`인 경우만 가입을 진행합니다. 비밀번호 재설정
메일 기능은 현재 포함하지 않습니다.

참고: [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect),
[GitHub OAuth 웹 흐름](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps).

## 운영 · 검증

회원 비밀번호는 Argon2id 해시로 저장하고 로그인 세션은 서버 DB에서 폐기할 수 있습니다.
익명 CSRF 세션은 DB 행을 만들지 않는 30분짜리 서명 쿠키이며 새 발급은 IP당 시간당
300회로 제한합니다. 기존 익명 DB 세션은 마이그레이션 때 제거됩니다.
세션 쿠키는 HttpOnly, SameSite=Lax이며 HTTPS에서는 Secure 및 `__Host-` 접두사를 사용합니다.
쓰기 API는 Origin과 CSRF 토큰을 검사하고, 로그인·회원가입·댓글 작성에 DB 기반 속도 제한을 적용합니다.
댓글 HTML은 실행하지 않고 텍스트로 표시합니다. 이메일은 댓글 API에 노출하지 않습니다.
`ADMIN_USER_IDS`에 지정한 사용자는 다른 회원의 댓글을 삭제할 수 있습니다.
관리자 ID는 `users` 테이블의 `id`를 확인해 설정합니다.

```sh
cd server
python -m unittest -v test_app.py
curl http://127.0.0.1:8080/api/health
sudo journalctl -u habang -n 50 --no-pager
```

실제 소셜 로그인 성공 검증에는 운영자 OAuth 설정과 사용자의 동의가 필요합니다.
테스트는 회원가입·로그인·세션 회전/폐기, CSRF, 페이지 분리·지속 저장,
작성자 권한, 파일 접근 차단, 입력 검증, 속도 제한, OAuth state/PKCE를 확인합니다.

SQLite 실행 중 DB 파일만 복사하면 WAL의 최신 기록을 놓칠 수 있습니다.
Python `sqlite3.Connection.backup()`으로 백업하고 복구한 DB로 확인하세요.
백업은 서버 밖에도 보관합니다.

## 공개 도메인과 Cloudflare Tunnel

Cloudflare에 기존 도메인을 추가하고 DNS 레코드를 가져온 뒤, 등록기관에서 지정된
네임서버로 전환합니다. Tunnel의 공개 애플리케이션 경로는 서비스
`http://127.0.0.1:8080`으로 연결합니다. 도메인 등록기관 이전은 필요하지 않습니다.

서버의 `/srv/files/bin/cloudflared`와 `cloudflared.service.example`을 사용할 수 있습니다.
터널 토큰은 `/srv/files/config/cloudflared.token`에 저장하고 권한을 600으로 지정합니다.
토큰을 Git에 올리거나 실행 명령어 인자에 직접 넣지 않습니다.
공개 경로를 적용하기 전에 `BASE_URL`과 Google/GitHub의 콜백 주소를 공개 도메인으로
함께 변경해야 합니다. 현재 운영 주소의 DNS 레코드를 먼저 확인하고 전환하세요.
`ALIAS_HOSTS=www.habang222.pro,habang.taila77bea.ts.net`처럼 이전 주소와 www 주소를
등록하면 GET/HEAD 요청은 BASE_URL의 같은 경로로 이동합니다. 별칭 주소에서는
쓰기 요청을 허용하지 않으므로 로그인·댓글은 기본 주소에서 진행합니다.
