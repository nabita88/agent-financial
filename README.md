# Korean Stock Query Agent

한국 주식 자연어 질의를 정규화된 파라미터와 사전 정의 Repository 실행 경로 변환하는 금융 Q&A 에이전트입니다. FastAPI 백엔드, Writer·Checker·Router 기반 질의 처리, React/Vite 프론트엔드, SQLite·MariaDB Repository로 구성했습니다.

> 외부 LLM API나 운영 DB 없이 클론 후 바로 실행 할 수 있도록 검증용 합성 데이터(2025-12-10~2025-12-12)를 내장했습니다. 개발 단계에서는 pykrx 기반 KRX 일별 마감 시세 데이터를 수집해 검증했으며, 2025년 12월 KRX 정보데이터시스템의 회원제 전환(KRX Data Marketplace 개편) 이후 공개 저장소에는 데이터 재배포 이슈가 없는 합성 데이터를 탑재했습니다.

## 데모 영상

[![Korean Stock Query Agent 데모 영상](docs/images/demo_thumbnail.png)](https://www.youtube.com/watch?v=3lw7fPJa8sA)

▶️ [YouTube에서 데모 보기](https://www.youtube.com/watch?v=3lw7fPJa8sA)

데모 서버는 한시 운영했습니다. 전체 동작은 위 영상에서 확인할 수 있으며, [빠른 실행](#빠른-실행)으로 로컬에서 동일하게 재현할 수 있습니다.

## 해결하려는 문제

자유 형식 Text-to-SQL은 SQL 문법이 맞더라도 날짜, 종목 별칭, 금융 용어, 비교 기준을 잘못 해석할 수 있습니다. 이 프로젝트는 LLM의 역할을 질의 정규화와 보조 조건 추출로 제한하고, 실제 조회는 업무 규칙이 반영된 Repository에서 수행합니다.

```mermaid
flowchart LR
    U[사용자 질문] --> W[Writer / 정규화]
    W --> C[Checker / 조건 보존 검사]
    C --> R[Intent Router]
    R --> P[Query Parser]
    P --> E[전용 Task 실행기]
    E --> G[SQL Guard / 결과 검증]
    G --> D[(SQLite 또는 MariaDB)]
    D --> A[사용자 응답]
    A --> F[FastAPI / React UI]
```

핵심 원칙은 다음과 같습니다.

- 날짜·종목·수치처럼 규칙으로 확정 가능한 값은 결정적으로 처리합니다.
- 사용자 입력을 SQL 문자열에 직접 이어 붙이지 않고 Repository 파라미터로 바인딩합니다.
- 질문 불명확, 유효하지 않은 날짜, 데이터 없음, 조건 결과 0건을 서로 다른 상태로 구분해 처리합니다.
- 요청 날짜에 데이터가 없으면 임의로 재해석하지 않고 요청일과 최신 제공일을 함께 안내합니다.
- Repository 범위를 벗어난 질의는 환각 응답 대신 명확한 안내로 응답합니다.

## 주요 기능

| 기능 | 지원 예시 | 응답 요약 |
|---|---|---|
| 종목 시세 조회 | `삼성전자 2025-12-12 시가` | 시가·고가·저가·종가·거래량·등락률을 구분해 조회 |
| 조건식 종목검색 | `2025-12-12 등락률 7% 이상 종목` | 가격·등락률·절대 거래량·전일 대비 거래량 조건 |
| 기술지표 조회 | `2025-12-12 RSI 70 이상 종목` | RSI, 골든크로스, 데드크로스 |
| 질의 명확화 | `삼성전자 가격 알려줘` | 누락된 날짜 또는 종목을 구체적으로 질문 |
| 두 종목 비교 | `삼성전자와 SK하이닉스 2025-12-12 거래량 비교` | 종가·등락률·거래량·시가총액 비교 |
| 시장지수 조회 | `2025-12-12 KOSPI 지수 알려줘` | KOSPI·KOSDAQ 지수와 등락률 |
| 종목·시장 비교 | `2025-12-12 파마리서치 수익률이 코스닥 평균보다 높아?` | 종목 등락률과 동일 시장 평균 비교 |
| 시총등급 필터 | `시총등급이 중형주인 코스닥 종목 상위 5개` | KRX 등급 기반 대형주·중형주·소형주 조회 |

## 빠른 실행

### 백엔드: SQLite 데모

요구사항: Python 3.11 이상

```bash
python -m venv .venv
```

Linux/macOS:

```bash
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python scripts/run_local.py
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python scripts/run_local.py
```

실행 주소:

- Swagger UI: `http://127.0.0.1:8000/docs`
- Health: `http://127.0.0.1:8000/api/finance/health`
- Readiness: `http://127.0.0.1:8000/api/finance/ready`

### 프론트엔드

요구사항: Node.js 20 또는 22, npm 10 이상

```bash
cd frontend
npm ci --include=optional --no-audit --no-fund
npm run build
npm run dev
```

Vite 개발 서버는 `http://localhost:3000`에서 실행되며 `/api`를 `http://localhost:8000`으로 프록시합니다. 다른 백엔드를 사용할 때는 화면의 **API Base URL** 설정이나 `VITE_API_BASE_URL`을 사용합니다.

### Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

Windows PowerShell:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

## API 예시

```bash
curl -X POST http://127.0.0.1:8000/api/finance/qa \
  -H "Content-Type: application/json" \
  -d '{"user_id":"demo","original_query":"삼전 2025-12-12 종가","locale":"ko-KR"}'
```

```json
{
  "answer": "삼성전자의 2025-12-12 종가는 72,200원입니다.",
  "task_route": "route_to_task_1"
}
```

데이터가 없는 날짜는 재해석하지 않고 최신 제공일을 함께 안내합니다.

```json
{
  "answer": "삼성전자의 2099-01-01 데이터가 없습니다. 현재 제공되는 최신 데이터는 2025-12-12입니다.",
  "task_route": "route_to_task_1"
}
```

## 검증

단위·회귀·통합 테스트와 스모크 테스트, 민감정보 검사 스크립트를 갖추고 있으며 전체 테스트가 통과합니다.

```bash
python -m pip install -r requirements-dev.txt
python -m compileall -q api database graph models services lastsa experiments main.py
pytest -q
pytest -q --run-integration
python scripts/smoke_test.py
python scripts/scan_sensitive_data.py
python -m experiments.repository_vs_text2sql_benchmark --verify-only
python -m experiments.current_code_compatibility --verify-only
```

프론트엔드:

```bash
cd frontend
npm ci --include=optional --no-audit --no-fund
npm run build
```

## Repository vs Text-to-SQL 실험

50개 질의 실험 워크북을 기준으로 Repository 방식과 LLM Text-to-SQL 방식의 정확도를 비교했습니다.

| 분류 | 질의 수 | Repository | LLM Text-to-SQL | 차이 |
|---|---:|---:|---:|---:|
| 단순 조회 | 24 | 24/24 (100.0%) | 21/24 (87.5%) | +12.5%p |
| 비즈니스 모호성 | 19 | 19/19 (100.0%) | 12/19 (63.2%) | +36.8%p |
| Repository 미정의 | 7 | 1/7 (14.3%) | 4/7 (57.1%) | -42.8%p |
| **전체** | **50** | **44/50 (88.0%)** | **37/50 (74.0%)** | **+14.0%p** |

특히 **비즈니스 모호성 질의에서 +36.8%p** 차이가 났습니다. "대형주" 같은 용어를 LLM은 임의 기준으로 해석하지만, Repository는 KRX 공식 등급 기준을 코드에 고정해 일관된 결과를 보장합니다. Repository 미정의 7건에서 낮은 수치가 나온 것은 **환각 응답을 막기 위해 범위 밖 질의를 의도적으로 거절하도록 설계**한 결과이며, 이는 금융 도메인에서 잘못된 답변보다 명시적 거절이 안전하다는 설계 판단을 반영합니다.


## 프로젝트 구조

```text
api/            FastAPI 엔드포인트와 외부 응답 정리
graph/          Writer·Checker·Router·Parser·Task 실행기
database/       Repository, DB 연결, SQLite 합성 데이터
services/       SQL 검증, 종목 필터, 시장 비교, 데이터 가용성
lastsa/         기업명 추출과 종목 별칭 정규화
frontend/       React + TypeScript + Vite 채팅 UI
tests/          단위·회귀·90개 프롬프트·SQLite 통합 테스트
experiments/    50개 Repository vs Text-to-SQL 실험 자료
scripts/        로컬 실행, API 스모크, 민감정보 검사
docs/           아키텍처·지원 범위·검증 문서
```

## 설계상 선택

- **실데이터 검증, 합성 데이터 배포**: 개발·검증은 pykrx 기반 KRX 일별 마감 시세 데이터(장 마감 후 배치 수집)에서 수행했습니다. 2025년 12월 KRX가 정보데이터시스템을 회원제(KRX Data Marketplace)로 전환하고 자동 수집 정책을 강화함에 따라, 공개 저장소에는 라이선스·재배포 이슈가 없는 합성 데이터를 탑재해 누구나 즉시 재현할 수 있도록 했습니다. 데이터 스키마와 Repository 로직은 실데이터 환경과 동일합니다.
- **안전 우선**: 지원 범위 밖 질의는 0건 결과나 추측 응답으로 위장하지 않고 지원 범위를 명확히 안내합니다.

## 라이선스

포트폴리오 검토와 비상업적 평가를 위한 공개본입니다. 자세한 사용 범위는 [`LICENSE`](LICENSE)를 확인하십시오.
