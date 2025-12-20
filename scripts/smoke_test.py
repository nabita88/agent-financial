"""Run an offline portfolio smoke test against a temporary SQLite database."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="finance-agent-smoke-") as tmp:
        db_path = Path(tmp) / "demo.sqlite3"
        os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
        os.environ["AGENT_MODE"] = "rule_only"
        os.environ["ROUTER_LLM_ENABLED"] = "0"
        os.environ["SQL_SELF_DEBUG_ENABLED"] = "0"
        os.environ["SELF_CONSISTENCY_ENABLED"] = "0"

        from database.sqlite_demo import initialize_sqlite_demo
        from database.connection import reset_db_engine
        from graph.config import reload_config

        initialize_sqlite_demo(db_path)
        reset_db_engine()
        reload_config()

        from fastapi.testclient import TestClient
        from main import app

        def ask(client: TestClient, query: str, **extra):
            body = {"user_id": "smoke-test", "original_query": query, **extra}
            response = client.post("/api/finance/qa", json=body)
            response.raise_for_status()
            return response.json()

        with TestClient(app) as client:
            health = client.get("/api/finance/health")
            ready = client.get("/api/finance/ready")

            task1_close = ask(client, "삼전 2025-12-12 종가")
            task1_open = ask(client, "삼성전자 2025-12-12 시가")
            task1_volume = ask(client, "삼성전자 2025-12-12 거래량")
            invalid_date = ask(client, "삼성전자 2025-02-30 종가")
            no_data = ask(client, "삼성전자 2099-01-01 종가")

            task2 = ask(client, "2025-12-12 7% 넘게 오른 종목")
            task2_volume_lte = ask(client, "2025-12-12 거래량 500만주 이하 종목")
            task2_vague = ask(client, "2025-12-12 거래량 급증 종목")

            task3_rsi = ask(client, "2025-12-12 RSI 70 이상 종목")
            task3_golden = ask(client, "2025-12-12 골든크로스 종목")
            task3_dead = ask(client, "2025-12-12 데드크로스 종목")
            task3_unsupported = ask(client, "2025-12-12 볼린저 상단 돌파 종목")

            clarification = ask(client, "삼성전자 가격 알려줘")
            task5 = ask(client, "내 투자 위험을 분석해줘")
            task6 = ask(client, "삼성전자와 SK하이닉스 2025-12-12 거래량 비교")
            task7 = ask(client, "2025-12-12 KOSPI 지수 알려줘")
            task8 = ask(client, "2025-12-12 파마리서치 수익률이 코스닥 평균보다 높아?")
            task9 = ask(client, "시총등급이 중형주인 코스닥 종목 상위 5개")
            out_of_scope = ask(client, "내일 날씨 알려줘")

            classification = client.post(
                "/api/finance/classify",
                json={"user_id": "smoke-test", "original_query": "2025-12-12 KOSPI 지수"},
            )
            invalid_payload = client.post("/api/finance/qa", json={"user_id": "smoke-test"})
            extra_payload = client.post(
                "/api/finance/qa",
                json={
                    "user_id": "smoke-test",
                    "original_query": "삼성전자 2025-12-12 종가",
                    "unknown": "must-fail",
                },
            )

        assert health.status_code == 200
        assert ready.status_code == 200 and ready.json()["status"] == "ready"

        assert task1_close["task_route"] == "route_to_task_1" and "72,200원" in task1_close["answer"]
        assert "72,000원" in task1_open["answer"]
        assert "18,500,000주" in task1_volume["answer"]
        assert "유효하지 않은 날짜" in invalid_date["answer"]
        assert no_data["answer"] == (
            "삼성전자의 2099-01-01 데이터가 없습니다. "
            "현재 제공되는 최신 데이터는 2025-12-12입니다."
        )
        assert "질문을 이해할 수 없습니다" not in no_data["answer"]

        assert task2["task_route"] == "route_to_task_2" and "파마리서치" in task2["answer"]
        assert "LG에너지솔루션" in task2_volume_lte["answer"]
        assert "몇 배 또는 몇 %" in task2_vague["answer"]

        assert task3_rsi["task_route"] == "route_to_task_3" and "SK하이닉스" in task3_rsi["answer"]
        assert "삼성전자" in task3_golden["answer"]
        assert "NAVER" in task3_dead["answer"]
        assert "현재 데모에서는" in task3_unsupported["answer"]

        # Missing required fields are finalized by the clarification handler,
        # and the public route metadata reflects that actual final handler.
        assert clarification["task_route"] == "route_to_task_4" and "날짜" in clarification["answer"]
        assert task5["task_route"] == "route_to_task_5" and "거래내역" in task5["answer"]
        assert task6["task_route"] == "route_to_task_6" and "18,500,000주" in task6["answer"]
        assert task7["task_route"] == "route_to_task_7" and "2,880.00" in task7["answer"]
        assert task8["task_route"] == "route_to_task_8" and "시장 평균" in task8["answer"]
        assert "종목 수가 부족" not in task8["answer"]
        assert task9["task_route"] == "route_to_task_9" and "파마리서치" in task9["answer"]
        assert out_of_scope["task_route"] == "route_to_task_4" and "국내 주식" in out_of_scope["answer"]

        assert classification.status_code == 200
        assert classification.json()["task_route"] == "route_to_task_7"
        assert invalid_payload.status_code == 422
        assert extra_payload.status_code == 422

        public_answers = [
            task1_close["answer"], task1_open["answer"], task1_volume["answer"],
            invalid_date["answer"], no_data["answer"], task2["answer"],
            task2_volume_lte["answer"], task2_vague["answer"], task3_rsi["answer"],
            task3_golden["answer"], task3_dead["answer"], task3_unsupported["answer"],
            clarification["answer"], task5["answer"], task6["answer"], task7["answer"],
            task8["answer"], task9["answer"], out_of_scope["answer"],
        ]
        forbidden = ("__CLARIFY__", "__REWRITE_SUCCESS__", "__SQL_FAILED__", "Traceback")
        assert all(not any(marker in answer for marker in forbidden) for answer in public_answers)

        print(
            json.dumps(
                {
                    "status": "PASS",
                    "checks": {
                        "health": health.status_code,
                        "ready": ready.status_code,
                        "task1_metrics": [task1_close["task_route"], task1_open["task_route"], task1_volume["task_route"]],
                        "invalid_date": invalid_date["answer"],
                        "task1_no_data": no_data["answer"],
                        "task2": task2["task_route"],
                        "task2_operator": task2_volume_lte["task_route"],
                        "task2_clarification": task2_vague["answer"],
                        "task3_rsi": task3_rsi["task_route"],
                        "task3_golden": task3_golden["task_route"],
                        "task3_dead": task3_dead["task_route"],
                        "task3_unsupported": task3_unsupported["answer"],
                        "task4_clarification": clarification["answer"],
                        "task5": task5["task_route"],
                        "task6": task6["task_route"],
                        "task7": task7["task_route"],
                        "task8": task8["task_route"],
                        "task9": task9["task_route"],
                        "out_of_scope": out_of_scope["task_route"],
                        "classify": classification.status_code,
                        "invalid_request": invalid_payload.status_code,
                        "extra_field_rejected": extra_payload.status_code,
                        "internal_marker_leak": False,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
