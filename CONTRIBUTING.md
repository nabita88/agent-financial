# Contributing

## 개발 환경

- Python 3.11 이상
- Node.js 20 또는 22
- npm 10 이상

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

프론트엔드:

```bash
cd frontend
npm ci --include=optional --no-audit --no-fund
```

## 변경 전 검증

```bash
python -m compileall -q api database graph models services lastsa experiments main.py
python scripts/scan_sensitive_data.py
pytest -q
pytest -q --run-integration
python scripts/smoke_test.py
python -m experiments.repository_vs_text2sql_benchmark --verify-only
python -m experiments.current_code_compatibility --verify-only
cd frontend && npm run build
```

외부 MariaDB나 LLM이 필요한 테스트는 자격증명을 안전하게 주입한 별도 환경에서만 실행합니다.

## Pull Request 체크

- 핵심 날짜·종목·수치·비교 조건이 재작성 과정에서 사라지지 않는지 확인합니다.
- 새 라우팅 규칙에는 README 표현과 경계값을 포함한 회귀 테스트를 추가합니다.
- 날짜 문자열은 실제 달력 검증을 거치며, 유효하지 않은 날짜와 데이터 없음을 구분합니다.
- 빈 결과를 지원 기능처럼 위장하지 않고 `0건`, `데이터 없음`, `미지원`을 구분합니다.
- SQL은 문자열 보간보다 Repository의 파라미터 바인딩을 사용합니다.
- `.env`, DB 덤프, 로그, `node_modules`, `dist`, 로컬 SQLite 파일을 포함하지 않습니다.
- 문서의 성능 수치는 동일 평가셋·실행 명령·제한사항을 함께 기록합니다.
