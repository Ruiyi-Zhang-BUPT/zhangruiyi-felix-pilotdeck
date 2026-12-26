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
    public_skill,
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
    assert "10" in properties["limit"]["description"]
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
    assert upstream.calls == [("list_skills", {"query": "", "limit": 10})]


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
        self.extra_headers: dict[str, dict[str, str]] = {}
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
                for header, value in state.extra_headers.get(self.path, {}).items():
                    self.send_header(header, value)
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
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

    assert client.health() == {"status": "ok"}

    request = fake_server.requests[-1]
    assert request["method"] == "GET"
    assert request["path"] == "/health"
    assert request["body"] is None
    # 令牌只发给需要鉴权的目录调用，不发给公开的健康检查。
    assert "authorization" not in request["headers"]


def test_http_list_skills_normalizes_items_and_sends_bearer(
    monkeypatch: pytest.MonkeyPatch,
    fake_server: _FakePilotDeckServer,
) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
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
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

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


def test_http_list_skills_honours_limit_locally(
    monkeypatch: pytest.MonkeyPatch, fake_server: _FakePilotDeckServer
) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [
                {"slug": "one", "name": "One", "description": "", "scope": "builtin"},
                {"slug": "two", "name": "Two", "description": "", "scope": "builtin"},
            ]
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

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

    monkeypatch.setenv("PILOTDECK_TOKEN", "")
    HttpPilotDeck(base_url=fake_server.base_url, timeout=1).list_skills()

    assert "authorization" not in fake_server.requests[-1]["headers"]


def test_http_list_skills_falls_back_to_scope_groups(
    monkeypatch: pytest.MonkeyPatch,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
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
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

    catalog = client.list_skills(limit=50)

    assert catalog["engine"] == "live"
    assert catalog["count"] == 3
    assert [item["slug"] for item in catalog["items"]] == ["b", "u", "p"]
    assert [item["scope"] for item in catalog["items"]] == ["builtin", "user", "project"]
    for item in catalog["items"]:
        assert set(item) == {"slug", "name", "description", "scope"}
    assert "/secret" not in json.dumps(catalog, ensure_ascii=False)


def test_http_empty_items_does_not_resurrect_scope_groups(
    monkeypatch: pytest.MonkeyPatch,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [],
            "builtin": [{"slug": "b", "name": "B", "description": "", "scope": "builtin"}],
        },
    )
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

    assert client.list_skills(query="nothing") == {"count": 0, "items": [], "engine": "live"}


# --------------------------------------------------- loopback 边界与令牌唯一来源


def test_http_constructor_accepts_no_token_argument(fake_server: _FakePilotDeckServer) -> None:
    """令牌唯一来源是环境变量 PILOTDECK_TOKEN，没有构造参数（S2）。"""
    with pytest.raises(TypeError):
        HttpPilotDeck(base_url=fake_server.base_url, token="synthetic")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "base_url",
    [
        "https://127.0.0.1:3001",
        "ftp://127.0.0.1:3001",
        "http://example.com:3001",
        "http://127.0.0.1.evil.example:3001",
        "http://localhost.evil.example:3001",
        "http://[::2]:3001",
        "http://user:{secret}@127.0.0.1:3001",
        "http://127.0.0.1:3001/?token={secret}",
        "http://127.0.0.1:3001/#{secret}",
    ],
)
def test_http_rejects_non_loopback_or_credential_urls_without_echo(base_url: str) -> None:
    secret = "synthetic-credential-sentinel-4c1e"
    with pytest.raises(ValueError) as excinfo:
        HttpPilotDeck(base_url=base_url.format(secret=secret))

    message = str(excinfo.value)
    assert "base_url" in message
    assert secret not in message
    assert "evil.example" not in message


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:3001",
        "http://localhost:3001",
        "http://LOCALHOST:3001/",
        "http://[::1]:3001",
    ],
)
def test_http_accepts_loopback_hosts(base_url: str) -> None:
    client = HttpPilotDeck(base_url=base_url)
    assert client.base_url == base_url.rstrip("/")


def test_http_302_is_not_followed_and_token_never_reaches_redirect_target(
    monkeypatch: pytest.MonkeyPatch, fake_server: _FakePilotDeckServer
) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
    redirect_target = _FakePilotDeckServer()
    with redirect_target:
        fake_server.responses["/api/skills/list"] = (302, {"error": "moved"})
        fake_server.extra_headers["/api/skills/list"] = {
            "Location": f"{redirect_target.base_url}/elsewhere"
        }
        client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

        with pytest.raises(PilotDeckUnavailable) as excinfo:
            client.list_skills()

        assert "302" in str(excinfo.value)
        assert sentinel not in str(excinfo.value)
        # 源服务只收到最初那一次 POST；重定向目标服务完全收不到请求（也没有令牌）。
        assert [request["path"] for request in fake_server.requests] == ["/api/skills/list"]
        assert redirect_target.requests == []


def test_http_redirect_location_is_not_echoed_in_error(
    monkeypatch: pytest.MonkeyPatch, fake_server: _FakePilotDeckServer
) -> None:
    sentinel = "synthetic-bearer-sentinel-7f3a9c"
    monkeypatch.setenv("PILOTDECK_TOKEN", sentinel)
    fake_server.responses["/api/skills/list"] = (302, {"error": "moved"})
    fake_server.extra_headers["/api/skills/list"] = {
        "Location": f"http://127.0.0.1:1/leak-{sentinel}"
    }
    client = HttpPilotDeck(base_url=fake_server.base_url, timeout=1)

    with pytest.raises(PilotDeckUnavailable) as excinfo:
        client.list_skills()

    message = str(excinfo.value)
    assert "302" in message
    assert sentinel not in message
    assert sentinel not in repr(client)


# ------------------------------------------------------------- 共享四字段归一化


def test_public_skill_is_the_single_normalizer_with_stable_defaults() -> None:
    assert public_skill(None) is None
    assert public_skill("alpha") is None
    assert public_skill({"name": "No Slug"}) is None
    assert public_skill({"slug": ""}) is None
    assert public_skill({"slug": 42}) is None

    # 缺 name → 回退 slug；缺 description/scope → 空串；额外字段全部丢弃。
    assert public_skill(
        {"slug": "alpha", "name": "", "description": None, "scope": None, "path": "/secret", "mtime": 1}
    ) == {"slug": "alpha", "name": "alpha", "description": "", "scope": ""}
    assert public_skill({"slug": "alpha"}) == {
        "slug": "alpha",
        "name": "alpha",
        "description": "",
        "scope": "",
    }
    # 显式非空字段优先，scope 的组级缺省只在条目没有 scope 时使用。
    assert public_skill(
        {"slug": "alpha", "name": "Alpha", "description": "D", "scope": "user"},
        default_scope="project",
    ) == {"slug": "alpha", "name": "Alpha", "description": "D", "scope": "user"}
    assert public_skill(
        {"slug": "alpha", "name": "Alpha", "description": "D"}, default_scope="project"
    )["scope"] == "project"


def test_mcp_handler_normalizes_via_shared_helper(tmp_path: Path) -> None:
    class _BareCatalogUpstream(StubPilotDeck):
        def list_skills(self, query: str = "", limit: int = 20) -> dict[str, Any]:
            return {
                "count": 1,
                "items": [{"slug": "bare", "description": "D", "raw": "secret"}],
                "engine": "stub",
            }

    gateway, _ledger = _make_gateway(tmp_path)
    adapter = PilotDeckACPS(gateway, upstream=_BareCatalogUpstream())
    adapter.register()

    result = adapter.mcp.call_tool(SKILLS_TOOL_ID, {})

    assert result == {
        "count": 1,
        "items": [{"slug": "bare", "name": "bare", "description": "D", "scope": ""}],
        "engine": "stub",
    }
