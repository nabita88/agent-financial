# Finance Query Chat Frontend

React, TypeScript, Vite 기반 채팅 UI입니다. 기본 API Base URL은 빈 문자열이며 동일 origin의 `/api/finance/*`를 호출합니다.

기본 로컬 백엔드는 2025-12-10~2025-12-12 합성 SQLite 데이터를 사용합니다. 화면에 실시간 시세가 아니라는 점을 표시하고, 범위 밖 날짜는 백엔드가 최신 제공일과 함께 안내합니다.

## 지원 환경

- Node.js 20 또는 22
- npm 10 이상

Windows에서 생성된 `node_modules`를 Linux나 Docker로 복사하지 않습니다. 실행 운영체제에서 lockfile 기준으로 다시 설치합니다.

## 개발 실행

```bash
npm ci --include=optional --no-audit --no-fund
npm run typecheck
npm run dev
```

개발 서버는 `http://localhost:3000`에서 실행되며 Vite가 `/api`를 `http://localhost:8000`으로 프록시합니다.

다른 API 서버는 설정 패널의 **API Base URL** 또는 `.env.local`로 지정합니다.

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

## 프로덕션 빌드

Linux/macOS:

```bash
rm -rf node_modules dist .vite
npm ci --include=optional --no-audit --no-fund
npm run build
```

Windows PowerShell:

```powershell
Remove-Item node_modules, dist, .vite -Recurse -Force -ErrorAction SilentlyContinue
npm ci --include=optional --no-audit --no-fund
npm run build
```

`npm run build`는 artifact 삭제, native dependency 사전검사, TypeScript 검사, Vite build, dist asset 검증을 순서대로 수행합니다.

## 검증한 UI 계약

- 메타데이터 표시가 꺼져 있어도 응답 metadata를 저장하고 다시 켜면 표시
- HTTPS Clipboard API와 일반 HTTP fallback
- API Base URL 및 대화 localStorage 저장
- Health Check
- 실제 FastAPI 응답의 화면 렌더링
- desktop/mobile sidebar와 접근 가능한 버튼 이름

## Docker

```bash
docker build --no-cache -t finance-query-chat .
```

Node 20 Bookworm build stage 안에서 깨끗하게 설치·빌드하고, 최종 nginx stage에는 정적 산출물만 복사합니다.
