"""Tests run against a real PostgreSQL (docker compose locally, a service
container in CI) so JSONB, row locks and migrations are exercised for real."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

# Must be set before any app module reads settings.
TEST_DATABASE_URL = os.environ.get(
    "JOBTRAIL_TEST_DATABASE_URL",
    "postgresql+psycopg://jobtrail:jobtrail@localhost:5432/jobtrail_test",
)
os.environ["JOBTRAIL_DATABASE_URL"] = TEST_DATABASE_URL
os.environ["JOBTRAIL_LLM_PROVIDER"] = "rules"
os.environ["JOBTRAIL_TIMEZONE"] = "Asia/Taipei"
os.environ.pop("JOBTRAIL_API_KEY", None)

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import db  # noqa: E402
from app.main import app, get_llm  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

SAMPLE_JD = """職務名稱：AI 賦能應用工程師
工作內容：
1. 盤點部門既有作業流程，設計 AI 賦能的自動化流程
2. 使用 n8n 串接內部系統與 LLM，建立工作流
3. 開發與維護 FastAPI 後端服務與 MCP 工具
條件要求：
1. 熟悉 n8n, Make, 或 Dify 等工作流自動化工具
2. 具備 API 串接與後端開發經驗，熟悉 FastMCP、FastAPI、Node.js 或 Python
3. 精通提示詞工程與上下文窗口管理
4. 具備流程再造能力與優秀的溝通能力
5. 2 年以上相關工作經驗
加分條件：
- 有 Docker、Kubernetes 部署經驗
- 熟悉 CI/CD
公司福利：
- 年終獎金、員工旅遊、免費零食
"""


class FakeLLM:
    """Scripted stand-in for a model. Each response is a dict (sent as JSON),
    a raw string, or an exception to raise."""

    name = "fake:test-model"

    def __init__(self, *responses: object) -> None:
        self.responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    def chat_json(self, messages, schema):
        self.calls.append(messages)
        if not self.responses:
            raise AssertionError("FakeLLM called more times than scripted")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, str):
            return response
        return json.dumps(response, ensure_ascii=False)


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    # Every test TRUNCATEs its tables: refuse anything that isn't a *_test database.
    database = TEST_DATABASE_URL.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        pytest.exit(
            f"拒絕在 {database!r} 上執行測試：測試會清空資料表，資料庫名稱必須以 _test 結尾",
            returncode=2,
        )
    if not db.ping():
        pytest.exit(
            f"PostgreSQL 無法連線（{TEST_DATABASE_URL}）。請先執行：docker compose up -d db",
            returncode=2,
        )
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.upgrade(config, "head")
    yield
    db.get_engine().dispose()


@pytest.fixture(autouse=True)
def clean_tables() -> Iterator[None]:
    yield
    with db.get_engine().begin() as conn:
        conn.execute(
            text(
                "TRUNCATE email_receipts, email_watch, job_events, job_analyses, jobs, profile RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture
def session() -> Iterator[Session]:
    with db.session_scope() as s:
        yield s


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.dependency_overrides[get_llm] = lambda: None
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def sample_jd() -> str:
    return SAMPLE_JD
