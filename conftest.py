"""Project-wide deterministic pytest configuration."""
from __future__ import annotations

import os

import pytest

# Safe defaults must be applied before application modules are imported.
os.environ.setdefault("AGENT_MODE", "rule_only")
os.environ.setdefault("ROUTER_LLM_ENABLED", "0")
os.environ.setdefault("SQL_SELF_DEBUG_ENABLED", "0")
os.environ.setdefault("SELF_CONSISTENCY_ENABLED", "0")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("SKIP_DB_TESTS", "1")
os.environ.setdefault("OPENAI_API_KEY", "")


def pytest_addoption(parser):
    parser.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help="Run complete application-flow tests.",
    )
    parser.addoption(
        "--run-external",
        action="store_true",
        default=False,
        help="Run tests that require live MariaDB or external APIs.",
    )


def pytest_configure(config):
    markers = {
        "integration": "complete application flow; opt in with --run-integration",
        "external": "live MariaDB or external API; opt in with --run-external",
        "slow": "long-running regression or evaluation test",
        "regression": "coverage for a previously observed defect",
    }
    for name, description in markers.items():
        config.addinivalue_line("markers", f"{name}: {description}")


def pytest_collection_modifyitems(config, items):
    run_integration = config.getoption("--run-integration")
    run_external = config.getoption("--run-external")
    skip_integration = pytest.mark.skip(
        reason="integration test disabled; pass --run-integration"
    )
    skip_external = pytest.mark.skip(
        reason="external-service test disabled; pass --run-external"
    )

    for item in items:
        if "external" in item.keywords and not run_external:
            item.add_marker(skip_external)
        elif "integration" in item.keywords and not run_integration:
            item.add_marker(skip_integration)
