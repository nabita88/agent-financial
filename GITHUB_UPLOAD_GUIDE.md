# GitHub Upload Guide

권장 저장소 이름:

```text
financial-query-agent
```

## 공개 전 최종 검사

```bash
python -m pip install -r requirements-dev.txt
python -m compileall -q api database graph models services lastsa experiments main.py
pytest -q
pytest -q --run-integration
python scripts/smoke_test.py
python scripts/scan_sensitive_data.py
python -m experiments.repository_vs_text2sql_benchmark --verify-only
python -m experiments.current_code_compatibility --verify-only
cd frontend
npm ci --include=optional --no-audit --no-fund
npm run build
cd ..
docker compose config --quiet
```

다음 파일과 폴더가 없어야 합니다.

```text
.env
node_modules/
dist/
__pycache__/
.pytest_cache/
*.pyc
*.log
*.sqlite3
*.pem
*.key
```

## 새 저장소에 올리기

GitHub에서 빈 저장소를 만든 뒤 프로젝트 루트에서 실행합니다.

```bash
git init
git add .
git commit -m "Initial public portfolio release"
git branch -M main
git remote add origin https://github.com/<YOUR_GITHUB_ID>/financial-query-agent.git
git push -u origin main
```

## GitHub에서 확인할 항목

- Backend CI: Python compile, pytest, 90개 프롬프트, smoke, 실험 검증
- Frontend production build: clean `npm ci`, TypeScript, Vite build
- Docker build: Compose model과 backend/frontend image build
- Repository guard: 비밀정보와 로컬 artifact 차단

모든 workflow가 녹색인 commit 또는 release tag를 포트폴리오에 연결합니다.

권장 Topics:

```text
fastapi react langgraph repository-pattern financial-data korean-stock-market ai-agent
```

## 공개하면 안 되는 값

- 실제 OpenAI·CLOVA·DART 키
- 운영 MariaDB/RDS 호스트와 비밀번호
- 개인 이메일·전화번호·주소
- SSH config와 개인키
- 원본 XLSX의 작성자·로컬 경로 메타데이터
- 실사용자 금융 질의와 거래내역
