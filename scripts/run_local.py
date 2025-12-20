"""Create a synthetic SQLite database and run the API locally.

This entry point is intentionally cross-platform and requires no MariaDB or
LLM key. It is the fastest way to verify the public portfolio application.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--db-path",
        type=Path,
        default=PROJECT_ROOT / "database" / "demo.sqlite3",
    )
    parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="Reuse an existing SQLite file instead of recreating demo data.",
    )
    parser.add_argument(
        "--agent-mode",
        choices=("rule_only", "hybrid", "llm_first"),
        default="rule_only",
        help="Agent mode for this local process (default: rule_only).",
    )
    parser.add_argument(
        "--enable-llm-router",
        action="store_true",
        help="Enable the OpenAI router explicitly; requires OPENAI_API_KEY.",
    )
    parser.add_argument("--reload", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    from database.sqlite_demo import initialize_sqlite_demo

    db_path = initialize_sqlite_demo(
        args.db_path,
        force=not args.keep_existing,
    )
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["AGENT_MODE"] = args.agent_mode
    os.environ["ROUTER_LLM_ENABLED"] = "1" if args.enable_llm_router else "0"
    os.environ.setdefault("SQL_SELF_DEBUG_ENABLED", "0")
    os.environ.setdefault("SELF_CONSISTENCY_ENABLED", "0")

    # Imports below intentionally happen after environment configuration.
    from database.connection import reset_db_engine
    from graph.config import reload_config
    import uvicorn

    reset_db_engine()
    reload_config()

    print(f"Demo database: {db_path}")
    print(f"API docs: http://{args.host}:{args.port}/docs")
    print(f"Health:   http://{args.host}:{args.port}/api/finance/health")
    uvicorn.run(
        "main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
