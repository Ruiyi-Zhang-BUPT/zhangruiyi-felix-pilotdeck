"""Ticket 01：PilotDeck 技能目录与技能简介能力登记。

只走公开接口：PilotDeckACPS.register()、registry 发现结果、StubPilotDeck、
HttpPilotDeck。HTTP 归一化测试使用 127.0.0.1 上的临时 stub server，绝不访问真实 3001。
"""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from acps_refactored.aic import validate_aic
from acps_refactored.audit import AuditLedger
from acps_refactored.gateway import ACPsGateway
from acps_refactored.models import ActorState, DataClass

from pilotdeck_acps.adapter import (
    AGENT_AIC,
    OPERATOR_AIC,
    PURPOSE,
    SKILL_BRIEF_ID,
    SKILLS_TOOL_ID,
    PilotDeckACPS,
)
from pilotdeck_acps.upstream import (
    HttpPilotDeck,
    PilotDeckUnavailable,
    PilotDeckUpstream,
    StubPilotDeck,
)

FIXED_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
EXPECTED_SLUGS = [
    "audio-transcription",
    "code-review",
    "data-analysis",
    "document-writer",
    "test-runner",
]


def _make_gateway(tmp_path: Path) -> tuple[ACPsGateway, AuditLedger]:
    ledger = AuditLedger(tmp_path / "audit-ledger.jsonl")
    return ACPsGateway(ledger=ledger, clock=lambda: FIXED_NOW), ledger


@pytest.fixture
def wired(tmp_path: Path) -> tuple[PilotDeckACPS, ACPsGateway, StubPilotDeck, AuditLedger]:
    gateway, ledger = _make_gateway(tmp_path)
    upstream = StubPilotDeck()
    adapter = PilotDeckACPS(gateway, upstream=upstream)
    adapter.register()
    return adapter, gateway, upstream, ledger


# --------------------------------------------------------------------- 能力登记


def test_register_exposes_both_capabilities_with_contract(wired) -> None:
    adapter, gateway, _upstream, ledger = wired

    tool_record = gateway.registry.get(SKILLS_TOOL_ID)
    brief_record = gateway.registry.get(SKILL_BRIEF_ID)
    assert tool_record is not None
    assert brief_record is not None
    assert tool_record.agent_aic == AGENT_AIC
    assert brief_record.agent_aic == AGENT_AIC

    tool = tool_record.capability
    assert tool.id == SKILLS_TOOL_ID
    assert tool.binding == "mcp"
    assert tool.allowed_purposes == (PURPOSE,)
    # lead 裁决（2026-12-26）：元数据按 internal 声明；上限覆盖可选的
    # contact_phone（sensitive_personal），才能走到默认 MASK 路径。
    assert tool.max_data_class is DataClass.SENSITIVE_PERSONAL
    assert tool.allow_raw_sensitive is False
    assert tool.input_fields == ("query", "limit", "contact_phone")

    brief = brief_record.capability
    assert brief.id == SKILL_BRIEF_ID
    assert brief.binding == "a2a"
    assert brief.allowed_purposes == (PURPOSE,)
    assert brief.max_data_class is DataClass.SENSITIVE_PERSONAL
    assert brief.allow_raw_sensitive is False
    assert brief.input_fields is None

    # 登记本身不写审计。
    assert list(ledger.records()) == []


def test_mcp_tool_schema_is_the_public_field_contract(wired) -> None:
    adapter, _gateway, _upstream, _ledger = wired

    tools = adapter.mcp.list_tools()
    assert [tool["name"] for tool in tools] == [SKILLS_TOOL_ID]
    schema = tools[0]["inputSchema"]
    assert schema["type"] == "object"
    properties = schema["properties"]
    assert set(properties) == {"query", "limit", "contact_phone"}
    assert properties["query"]["type"] == "string"
    assert properties["limit"]["type"] == "integer"
    assert properties["contact_phone"]["type"] == "string"
    assert tools[0]["description"]


def test_a2a_agent_card_declares_skill_brief(wired) -> None:
    adapter, _gateway, _upstream, _ledger = wired

    card = adapter.agent.agent_card()
    assert card["name"] == "PilotDeck Skill Agent"
    assert [skill["id"] for skill in card["skills"]] == [SKILL_BRIEF_ID]
    assert card["skills"][0]["name"] == "PilotDeck 技能简介"
    assert card["skills"][0]["description"]


def test_construction_alone_does_not_register_or_activate(tmp_path: Path) -> None:
    gateway, _ledger = _make_gateway(tmp_path)
    PilotDeckACPS(gateway, upstream=StubPilotDeck())

    assert gateway.registry.list() == []
    assert gateway.registry.get_actor_state(AGENT_AIC) is None
    assert gateway.registry.get_actor_state(OPERATOR_AIC) is None


def test_discover_by_purpose_returns_both_bindings(wired) -> None:
    _adapter, gateway, _upstream, _ledger = wired

    records = gateway.registry.discover(purpose=PURPOSE)
    assert {record.capability.id for record in records} == {SKILLS_TOOL_ID, SKILL_BRIEF_ID}
    assert {record.capability.binding for record in records} == {"mcp", "a2a"}
    assert gateway.registry.discover(purpose="research") == []


def test_register_activates_agent_and_operator_actors(wired) -> None:
    _adapter, gateway, _upstream, _ledger = wired

    assert gateway.registry.get_actor_state(AGENT_AIC) is ActorState.ACTIVE
    assert gateway.registry.get_actor_state(OPERATOR_AIC) is ActorState.ACTIVE


def test_aic_constants_validate_with_demo_salt() -> None:
    assert validate_aic(AGENT_AIC, "0x1234") == AGENT_AIC
    assert validate_aic(OPERATOR_AIC, "0x1234") == OPERATOR_AIC
    assert AGENT_AIC != OPERATOR_AIC


def test_mcp_handler_forwards_query_and_limit_to_upstream(wired) -> None:
    adapter, _gateway, upstream, _ledger = wired

    result = adapter.mcp.call_tool(
        SKILLS_TOOL_ID,
        {"query": "code", "limit": 1, "contact_phone": "13800138000"},
    )

    assert result["engine"] == "stub"
    assert [item["slug"] for item in result["items"]] == ["code-review"]
    assert upstream.calls == [("list_skills", {"query": "code", "limit": 1})]


def test_mcp_handler_defaults_query_and_limit(wired) -> None:
    adapter, _gateway, upstream, _ledger = wired

    result = adapter.mcp.call_tool(SKILLS_TOOL_ID, {})

    assert result["count"] == 5
    assert upstream.calls == [("list_skills", {"query": "", "limit": 20})]


# ----------------------------------------------------------------- 降级桩行为


def test_stub_health_and_catalog_shape() -> None:
    stub = StubPilotDeck()
    assert isinstance(stub, PilotDeckUpstream)
    assert stub.health() == {"status": "ok", "engine": "stub"}

    catalog = stub.list_skills()
    assert set(catalog) == {"count", "items", "engine"}
    assert catalog["engine"] == "stub"
    assert catalog["count"] == 5
    assert [item["slug"] for item in catalog["items"]] == EXPECTED_SLUGS
    for item in catalog["items"]:
        assert set(item) == {"slug", "name", "description", "scope"}
        assert item["scope"] == "builtin"
        assert item["name"] and item["description"]


def test_stub_filters_query_and_applies_limit() -> None:
    stub = StubPilotDeck()

    assert [item["slug"] for item in stub.list_skills(query="code")["items"]] == ["code-review"]
    assert [item["slug"] for item in stub.list_skills(query="DATA")["items"]] == ["data-analysis"]
    assert stub.list_skills(query="no-such-skill") == {
        "count": 0,
        "items": [],
        "engine": "stub",
    }

    limited = stub.list_skills(limit=2)
    assert limited["count"] == 2
    assert [item["slug"] for item in limited["items"]] == EXPECTED_SLUGS[:2]
    assert stub.list_skills(limit=0) == {"count": 0, "items": [], "engine": "stub"}

    filtered = stub.list_skills(query="writ", limit=1)
    assert [item["slug"] for item in filtered["items"]] == ["document-writer"]


def test_stub_records_calls() -> None:
    stub = StubPilotDeck()
    stub.health()
    stub.list_skills(query="code", limit=3)

    assert stub.calls == [
        ("health", {}),
        ("list_skills", {"query": "code", "limit": 3}),
    ]


# --------------------------------------------------------------- HttpPilotDeck


class _FakePilotDeckServer:
    """127.0.0.1 上的临时 PilotDeck HTTP stub；只用于本测试文件。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: dict[str, tuple[int, Any]] = {}
        state = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A002
                return

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length else b""
                state.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "body": json.loads(raw_body.decode("utf-8")) if raw_body else None,
                    }
                )
                status, payload = state.responses.get(
                    self.path, (404, {"error": "not found"})
                )
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _handle
            do_POST = _handle

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_FakePilotDeckServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def fake_server() -> Iterator[_FakePilotDeckServer]:
    with _FakePilotDeckServer() as server:
        yield server


def _unused_local_url() -> str:
    """取一个刚释放的本地端口，保证连接被拒绝且不碰真实 3001。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("method", ["health", "list_skills"])
def test_http_unreachable_raises_pilotdeck_unavailable(monkeypatch, method: str) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
    client = HttpPilotDeck(base_url=_unused_local_url(), timeout=0.2)

    with pytest.raises(PilotDeckUnavailable):
        getattr(client, method)()


def test_http_error_messages_never_contain_the_token(
    monkeypatch, fake_server: _FakePilotDeckServer
) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
    fake_server.responses["/api/skills/list"] = (401, {"error": "unauthorized"})
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

    with pytest.raises(PilotDeckUnavailable) as excinfo:
        client.list_skills()

    assert "401" in str(excinfo.value)
    assert sentinel not in str(excinfo.value)
    assert sentinel not in repr(client)


def test_http_unreachable_error_never_contains_the_token(monkeypatch) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
    client = HttpPilotDeck(base_url=_unused_local_url(), timeout=0.2)

    with pytest.raises(PilotDeckUnavailable) as excinfo:
        client.health()

    assert sentinel not in str(excinfo.value)


def test_http_health_gets_health_endpoint(fake_server: _FakePilotDeckServer) -> None:
    fake_server.responses["/health"] = (200, {"status": "ok"})
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token="synthetic")

    assert client.health() == {"status": "ok"}

    request = fake_server.requests[-1]
    assert request["method"] == "GET"
    assert request["path"] == "/health"
    assert request["body"] is None
    # 令牌只发给需要鉴权的目录调用，不发给公开的健康检查。
    assert "authorization" not in request["headers"]


def test_http_list_skills_normalizes_items_and_sends_bearer(
    fake_server: _FakePilotDeckServer,
) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "projectPath": "/Users/example/secret-project",
            "nextCursor": None,
            "items": [
                {
                    "slug": "alpha",
                    "name": "Alpha",
                    "description": "A",
                    "scope": "builtin",
                    "skillFile": "/Users/example/secret-project/alpha/SKILL.md",
                    "skillDir": "/Users/example/secret-project/alpha",
                    "mtime": 1700000000000,
                    "raw": "secret",
                },
                {"slug": "beta", "name": "Beta", "description": "B", "scope": "user"},
            ],
            "builtin": [
                {
                    "slug": "ignored-builtin",
                    "name": "Ignored",
                    "description": "",
                    "scope": "builtin",
                }
            ],
            "user": [],
            "project": [],
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token=sentinel)

    catalog = client.list_skills(query="al", limit=5)

    assert catalog == {
        "count": 2,
        "items": [
            {"slug": "alpha", "name": "Alpha", "description": "A", "scope": "builtin"},
            {"slug": "beta", "name": "Beta", "description": "B", "scope": "user"},
        ],
        "engine": "live",
    }
    serialized = json.dumps(catalog, ensure_ascii=False)
    for leaked in (
        "skillFile",
        "skillDir",
        "mtime",
        "raw",
        "/Users/example",
        "ignored-builtin",
        "projectPath",
    ):
        assert leaked not in serialized

    request = fake_server.requests[-1]
    assert request["method"] == "POST"
    assert request["path"] == "/api/skills/list"
    assert request["headers"]["authorization"] == f"Bearer {sentinel}"
    assert request["headers"]["content-type"] == "application/json"
    assert request["body"] == {"query": "al", "limit": 5}


def test_http_list_skills_honours_limit_locally(fake_server: _FakePilotDeckServer) -> None:
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [
                {"slug": "one", "name": "One", "description": "", "scope": "builtin"},
                {"slug": "two", "name": "Two", "description": "", "scope": "builtin"},
            ]
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token="")

    catalog = client.list_skills(limit=1)

    assert catalog["count"] == 1
    assert [item["slug"] for item in catalog["items"]] == ["one"]
    assert fake_server.requests[-1]["body"] == {"query": "", "limit": 1}
    assert "authorization" not in fake_server.requests[-1]["headers"]


def test_http_token_defaults_to_environment(fake_server: _FakePilotDeckServer, monkeypatch) -> None:
    sentinel = "synthetic-env-sentinel-8b2d"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
    fake_server.responses["/api/skills/list"] = (200, {"items": []})

    catalog = HttpPilotDeck(base_url=fake_server.base_url, timeout=1).list_skills()

    assert catalog == {"count": 0, "items": [], "engine": "live"}
    assert fake_server.requests[-1]["headers"]["authorization"] == f"Bearer {sentinel}"


def test_http_empty_token_means_no_authorization(
    fake_server: _FakePilotDeckServer, monkeypatch
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", "synthetic-env-sentinel-8b2d")
    fake_server.responses["/api/skills/list"] = (200, {"items": []})

    HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token="").list_skills()

    assert "authorization" not in fake_server.requests[-1]["headers"]


def test_http_list_skills_falls_back_to_scope_groups(
    fake_server: _FakePilotDeckServer,
) -> None:
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "builtin": [
                {
                    "slug": "b",
                    "name": "B",
                    "description": "",
                    "scope": "builtin",
                    "skillFile": "/secret/b/SKILL.md",
                    "mtime": 1,
                }
            ],
            "user": [{"slug": "u", "name": "U", "description": "d", "scope": "user"}],
            "project": [{"slug": "p", "name": "P", "description": "d"}],
            "projectPath": "/secret/project",
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token="")

    catalog = client.list_skills(limit=50)

    assert catalog["engine"] == "live"
    assert catalog["count"] == 3
    assert [item["slug"] for item in catalog["items"]] == ["b", "u", "p"]
    assert [item["scope"] for item in catalog["items"]] == ["builtin", "user", "project"]
    for item in catalog["items"]:
        assert set(item) == {"slug", "name", "description", "scope"}
    assert "/secret" not in json.dumps(catalog, ensure_ascii=False)


def test_http_empty_items_does_not_resurrect_scope_groups(
    fake_server: _FakePilotDeckServer,
) -> None:
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [],
            "builtin": [{"slug": "b", "name": "B", "description": "", "scope": "builtin"}],
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1, token="")

    assert client.list_skills(query="nothing") == {"count": 0, "items": [], "engine": "live"}
