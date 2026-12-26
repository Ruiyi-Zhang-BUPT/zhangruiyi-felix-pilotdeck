"""Ticket 03：demo 证据、conformance cases 与 live smoke。

只走公开入口：``pilotdeck_acps.cli.main`` / ``run_demo`` / ``run_live_smoke`` 与
证据文件。live-smoke 用 127.0.0.1 上的临时 HTTP server，不依赖真实 3001，不访问外网。
"""

from __future__ import annotations

import json
import socket
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

from acps_refactored.audit import AuditLedger

from pilotdeck_acps import cli
from pilotdeck_acps.adapter import (
    OPERATOR_AIC,
    PURPOSE,
    SKILL_BRIEF_ID,
    SKILLS_TOOL_ID,
)
from pilotdeck_acps.cli import (
    ARTIFACT_FILES,
    BOUNDARIES,
    CONSENT_ID,
    FIXED_NOW,
    LIVE_SMOKE_SCHEMA,
    MASKED_PHONE,
    REPORT_SCHEMA,
    SYNTHETIC_PHONE,
    TRACE_IDS,
    run_live_smoke,
)

LIST_ALLOW = "demo-pilotdeck-list-allow"
LIST_DENY = "demo-pilotdeck-list-deny"
BRIEF_ALLOW = "demo-pilotdeck-brief-allow"
REVOKED_DENY = "demo-pilotdeck-list-revoked-deny"
SKILL_FIELDS = {"slug", "name", "description", "scope"}
SENTINEL = "synthetic-pilotdeck-token-7f3a9c2d"


def _run_demo(tmp_path: Path) -> tuple[Path, dict]:
    out = tmp_path / "demo"
    assert cli.main(["demo", "--out", str(out)]) == 0
    return out, json.loads((out / "report.json").read_text(encoding="utf-8"))


def _paths_by_trace(report: dict) -> dict[str, dict]:
    return {path["trace_id"]: path for path in report["paths"]}


# --------------------------------------------------------------------- demo


def test_demo_writes_five_artifacts_and_report_contract(tmp_path: Path) -> None:
    out, report = _run_demo(tmp_path)

    assert sorted(p.name for p in out.iterdir() if p.is_file()) == sorted(ARTIFACT_FILES)
    assert report["schema"] == REPORT_SCHEMA == "acps-r-pilotdeck-demo-report/v0.1"
    assert report["engine"] == "stub"
    assert report["generated_at"] == "2026-12-26T12:00:00Z"
    assert report["fixed_now"] == "2026-12-26T12:00:00Z"
    assert FIXED_NOW == datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    assert report["counts"] == {"cases": 4, "allowed": 2, "denied": 2, "masked": 2}
    assert report["reason_codes"] == {"CONSENT_MISSING": 1, "CONSENT_REVOKED": 1}
    assert report["trace_ids"] == list(TRACE_IDS)
    assert report["ledger_verify"] == {"ok": True, "count": 4, "first_bad_seq": None}
    assert report["ledger"] == {"verify": [True, 4, None]}
    assert report["consent_id"] == CONSENT_ID
    assert report["boundaries"] == BOUNDARIES

    boundary_text = "\n".join(report["boundaries"])
    for keyword in ("合成数据", "stub", "非生产", "非合规认证", "真实 Agent"):
        assert keyword in boundary_text
    assert "schema 白名单" in boundary_text
    summary = (out / "summary.md").read_text(encoding="utf-8")
    for keyword in ("合成数据", "stub", "非生产", "非合规认证", "真实 Agent"):
        assert keyword in summary

    # Report is plain JSON: write → read round trip is identity.
    assert json.loads((out / "report.json").read_text(encoding="utf-8")) == report


def test_three_required_paths_have_expected_outcomes(tmp_path: Path) -> None:
    _, report = _run_demo(tmp_path)
    paths = _paths_by_trace(report)
    assert list(paths) == list(TRACE_IDS)
    assert sorted(path["audit_seq"] for path in report["paths"]) == [1, 2, 3, 4]

    allow = paths[LIST_ALLOW]
    assert allow["allowed"] is True
    assert allow["masked"] is True
    assert "MASK" in allow["obligations"]
    assert allow["reason_codes"] == []
    assert allow["effective_classes"] == ["internal", "sensitive_personal"]
    assert allow["binding"] == "mcp"
    assert allow["capability_id"] == SKILLS_TOOL_ID
    assert allow["purpose"] == PURPOSE
    assert allow["consent_id"] == CONSENT_ID
    assert allow["forwarded_payload"] == {
        "query": "code",
        "limit": 2,
        "contact_phone": MASKED_PHONE,
    }
    assert allow["result"]["engine"] == "stub"
    assert allow["result"]["count"] == 1
    assert allow["result"]["items"][0]["slug"] == "code-review"

    deny = paths[LIST_DENY]
    assert deny["allowed"] is False
    assert deny["masked"] is False
    assert deny["reason_codes"] == ["CONSENT_MISSING"]
    assert deny["obligations"] == []
    assert deny["forwarded_payload"] is None
    assert deny["result"] is None
    assert deny["consent_id"] is None

    brief = paths[BRIEF_ALLOW]
    assert brief["allowed"] is True
    assert brief["masked"] is True
    assert brief["binding"] == "a2a"
    assert brief["capability_id"] == SKILL_BRIEF_ID
    assert brief["reason_codes"] == []
    forwarded = brief["forwarded_payload"]
    assert forwarded["role"] == "ROLE_USER"
    assert forwarded["parts"][0]["data"] == {
        "slug": "code-review",
        "contact_phone": MASKED_PHONE,
    }
    data = brief["result"]["parts"][0]["data"]
    assert data["found"] is True
    assert data["skill"]["slug"] == "code-review"
    assert set(data["skill"]) == SKILL_FIELDS

    revoked = paths[REVOKED_DENY]
    assert revoked["allowed"] is False
    assert revoked["reason_codes"] == ["CONSENT_REVOKED"]
    assert revoked["forwarded_payload"] is None
    assert revoked["result"] is None
    assert revoked["consent_id"] == CONSENT_ID


def test_ledger_and_traces_verify_end_to_end(tmp_path: Path) -> None:
    out, report = _run_demo(tmp_path)

    ledger = AuditLedger(out / "audit-ledger.jsonl")
    assert ledger.verify() == (True, 4, None)
    assert report["ledger_verify"] == {"ok": True, "count": 4, "first_bad_seq": None}
    assert len([line for line in (out / "audit-ledger.jsonl").read_text().splitlines() if line.strip()]) == 4

    traces = json.loads((out / "trace.json").read_text(encoding="utf-8"))
    assert list(traces) == list(TRACE_IDS)
    for trace_id in TRACE_IDS:
        events = traces[trace_id]
        assert len(events) == 1
        event = events[0]
        assert event["trace_id"] == trace_id
        assert event["event_type"] == "interaction.decision"
        assert event["capability_id"] == (
            SKILL_BRIEF_ID if trace_id == BRIEF_ALLOW else SKILLS_TOOL_ID
        )
        assert ledger.trace(trace_id) == events

    decisions = {trace_id: traces[trace_id][0]["decision"] for trace_id in TRACE_IDS}
    assert decisions == {
        LIST_ALLOW: "allow",
        LIST_DENY: "deny",
        BRIEF_ALLOW: "allow",
        REVOKED_DENY: "deny",
    }
    # trace.json is a plain JSON mapping and round-trips exactly.
    assert json.loads(json.dumps(traces, ensure_ascii=False)) == traces


def test_raw_synthetic_phone_only_lives_in_conformance_cases(tmp_path: Path) -> None:
    out, report = _run_demo(tmp_path)

    for name in ("audit-ledger.jsonl", "report.json", "trace.json", "summary.md"):
        text = (out / name).read_text(encoding="utf-8")
        assert SYNTHETIC_PHONE not in text, name

    # Prove masking actually happened rather than the phone simply being absent.
    report_text = (out / "report.json").read_text(encoding="utf-8")
    assert MASKED_PHONE in report_text
    stored = json.loads(report_text)
    for path in stored["paths"]:
        if path["allowed"]:
            assert MASKED_PHONE in json.dumps(path["forwarded_payload"], ensure_ascii=False)
        assert SYNTHETIC_PHONE not in json.dumps(path, ensure_ascii=False)

    # The oracle input snapshot deliberately keeps the synthetic raw request.
    cases = json.loads((out / "conformance-cases.json").read_text(encoding="utf-8"))
    assert SYNTHETIC_PHONE in json.dumps(cases, ensure_ascii=False)


def test_conformance_cases_are_json_roundtrippable_and_shaped(tmp_path: Path) -> None:
    out, report = _run_demo(tmp_path)
    payload = json.loads((out / "conformance-cases.json").read_text(encoding="utf-8"))

    assert payload["schema"] == "acps-r-conformance/v0.1"
    cases = payload["cases"]
    assert len(cases) == report["counts"]["cases"] == 4
    assert [case["case_id"] for case in cases] == list(TRACE_IDS)
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload
    assert json.loads(json.dumps(payload, ensure_ascii=False, sort_keys=True)) == payload

    paths = _paths_by_trace(report)
    by_id = {case["case_id"]: case for case in cases}
    for case in cases:
        assert set(case) == {
            "case_id",
            "capability",
            "actor_state",
            "consent",
            "request",
            "now",
            "observed",
        }
        assert case["actor_state"] == "active"
        assert case["now"] == "2026-12-26T12:00:00Z"
        request = case["request"]
        assert request["actor"] == OPERATOR_AIC
        assert request["purpose"] == PURPOSE
        assert request["declared_classes"] == ["internal"]
        assert request["trace_id"] == case["case_id"]
        assert set(case["observed"]) == {
            "allowed",
            "reason_codes",
            "obligations",
            "effective_classes",
        }
        path = paths[case["case_id"]]
        for key in ("allowed", "reason_codes", "obligations", "effective_classes"):
            assert case["observed"][key] == path[key]

    # Consent is a real serialized object on allow, None on missing-consent, revoked on ④.
    assert by_id[LIST_DENY]["consent"] is None
    assert by_id[LIST_DENY]["request"]["consent_id"] is None
    consent = by_id[LIST_ALLOW]["consent"]
    assert consent["consent_id"] == CONSENT_ID
    assert consent["grantee"] == OPERATOR_AIC
    assert consent["capability_ids"] == [SKILLS_TOOL_ID, SKILL_BRIEF_ID]
    assert consent["purposes"] == [PURPOSE]
    assert consent["data_classes"] == ["internal", "sensitive_personal"]
    assert consent["allow_raw"] is False
    assert consent["expires_at"] == "2027-12-31T23:59:59Z"
    assert consent["revoked"] is False
    assert by_id[REVOKED_DENY]["consent"]["revoked"] is True
    assert by_id[REVOKED_DENY]["request"]["consent_id"] == CONSENT_ID

    list_capability = by_id[LIST_ALLOW]["capability"]
    assert list_capability["id"] == SKILLS_TOOL_ID
    assert list_capability["binding"] == "mcp"
    assert list_capability["input_fields"] == ["query", "limit", "contact_phone"]
    assert list_capability["allowed_purposes"] == [PURPOSE]
    assert list_capability["max_data_class"] == "sensitive_personal"
    assert list_capability["allow_raw_sensitive"] is False
    brief_capability = by_id[BRIEF_ALLOW]["capability"]
    assert brief_capability["id"] == SKILL_BRIEF_ID
    assert brief_capability["binding"] == "a2a"

    # Request payloads are the raw synthetic inputs the gateway evaluated.
    list_payload = {"query": "code", "limit": 2, "contact_phone": SYNTHETIC_PHONE}
    assert by_id[LIST_ALLOW]["request"]["payload"] == list_payload
    assert by_id[LIST_DENY]["request"]["payload"] == list_payload
    assert by_id[REVOKED_DENY]["request"]["payload"] == list_payload
    brief_payload = by_id[BRIEF_ALLOW]["request"]["payload"]
    assert brief_payload["role"] == "ROLE_USER"
    assert brief_payload["parts"][0]["data"] == {
        "slug": "code-review",
        "contact_phone": SYNTHETIC_PHONE,
    }
    assert brief_payload["messageId"] == paths[BRIEF_ALLOW]["forwarded_payload"]["messageId"]


def test_demo_rerun_replaces_evidence_in_same_directory(tmp_path: Path) -> None:
    out = tmp_path / "demo"
    assert cli.main(["demo", "--out", str(out)]) == 0
    first_report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    first_cases = json.loads((out / "conformance-cases.json").read_text(encoding="utf-8"))

    assert cli.main(["demo", "--out", str(out)]) == 0
    second_report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    second_cases = json.loads((out / "conformance-cases.json").read_text(encoding="utf-8"))

    assert first_report["counts"] == second_report["counts"]
    assert first_report["reason_codes"] == second_report["reason_codes"]
    assert [p["trace_id"] for p in first_report["paths"]] == [
        p["trace_id"] for p in second_report["paths"]
    ]
    assert first_cases["schema"] == second_cases["schema"]
    assert [case["case_id"] for case in first_cases["cases"]] == [
        case["case_id"] for case in second_cases["cases"]
    ]
    assert [case["observed"] for case in first_cases["cases"]] == [
        case["observed"] for case in second_cases["cases"]
    ]
    # The only per-run nonce is the A2A messageId generated inside adapter.brief.
    def without_message_id(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: ("<messageId>" if key == "messageId" else without_message_id(item))
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [without_message_id(item) for item in value]
        return value

    assert without_message_id(first_cases) == without_message_id(second_cases)
    lines = [
        line
        for line in (out / "audit-ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 4
    assert AuditLedger(out / "audit-ledger.jsonl").verify() == (True, 4, None)


# ---------------------------------------------------------------- live smoke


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


def test_live_smoke_without_token_is_degraded_and_skips_skills(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
    fake_server.responses["/health"] = (
        200,
        {
            "status": "ok",
            "engine": "live",
            "pid": 1189,
            "instanceId": "7cdcf8c5-ea6c-4382-8edc-e6ffd4378f3f",
            "timestamp": "2026-12-26T03:37:06.795Z",
            "startedAt": "2026-12-26T01:49:43.155Z",
            "installMode": "npm",
        },
    )
    out = tmp_path / "live-smoke-degraded.json"

    assert (
        cli.main(
            [
                "live-smoke",
                "--out",
                str(out),
                "--base-url",
                fake_server.base_url,
                "--timeout",
                "1",
            ]
        )
        == 0
    )

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema"] == LIVE_SMOKE_SCHEMA == "acps-r-pilotdeck-live-smoke/v0.1"
    assert data["base_url"] == fake_server.base_url
    assert data["at"].endswith("Z")
    datetime.fromisoformat(data["at"].replace("Z", "+00:00"))
    assert data["reachable"] is True
    assert data["degraded"] is True
    assert data["health"] == {"status": "ok", "http_status": 200, "engine": "live"}
    assert data["skills"] is None
    assert isinstance(data["note"], str) and data["note"]
    raw = out.read_text(encoding="utf-8")
    for local_identifier in ("pid", "instanceId", "startedAt", "installMode", "timestamp"):
        assert local_identifier not in raw

    # No token → /api/skills/list is never called; /health carries no Authorization header.
    assert [request["path"] for request in fake_server.requests] == ["/health"]
    assert "authorization" not in fake_server.requests[0]["headers"]


def test_live_smoke_with_token_queries_catalog_and_never_writes_token(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    fake_server.responses["/health"] = (200, {"status": "ok", "engine": "live"})
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [
                {
                    "slug": "code-review",
                    "name": "Code Review",
                    "description": "Review code changes.",
                    "scope": "builtin",
                    "path": "/Users/PRIVATE-PATH-SENTINEL/skills/code-review",
                    "mtime": 1766700000,
                    "raw": {"absolute_path": "/Users/PRIVATE-PATH-SENTINEL"},
                },
                {
                    "slug": "test-runner",
                    "name": "Test Runner",
                    "description": "Run the test suite.",
                    "scope": "builtin",
                },
                {
                    "slug": "data-analysis",
                    "name": "Data Analysis",
                    "description": "Analyze tabular data.",
                    "scope": "builtin",
                },
                {
                    "slug": "fourth-is-over-limit",
                    "name": "Fourth",
                    "description": "Should be cut by limit=3.",
                    "scope": "user",
                },
            ]
        },
    )
    out = tmp_path / "live-smoke.json"

    report = run_live_smoke(out, base_url=fake_server.base_url, timeout=1)

    raw = out.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data == report
    assert SENTINEL not in raw
    assert data["reachable"] is True
    assert data["degraded"] is False
    assert data["health"] == {"status": "ok", "http_status": 200, "engine": "live"}
    skills = data["skills"]
    assert skills["http_status"] == 200
    assert skills["count"] == 3
    sample = skills["sample"]
    assert [item["slug"] for item in sample] == [
        "code-review",
        "test-runner",
        "data-analysis",
    ]
    for item in sample:
        assert set(item) == SKILL_FIELDS
    for marker in ("PRIVATE-PATH-SENTINEL", "mtime", "absolute_path"):
        assert marker not in raw

    assert [request["path"] for request in fake_server.requests] == [
        "/health",
        "/api/skills/list",
    ]
    assert "authorization" not in fake_server.requests[0]["headers"]
    catalog_request = fake_server.requests[1]
    assert catalog_request["method"] == "POST"
    assert catalog_request["headers"]["authorization"] == f"Bearer {SENTINEL}"
    assert catalog_request["body"] == {"query": "", "limit": 3}


def test_live_smoke_token_present_but_catalog_rejected_degrades_without_token(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    fake_server.responses["/health"] = (200, {"status": "ok", "engine": "live"})
    fake_server.responses["/api/skills/list"] = (401, {"error": "unauthorized"})
    out = tmp_path / "live-smoke-401.json"

    assert (
        cli.main(
            [
                "live-smoke",
                "--out",
                str(out),
                "--base-url",
                fake_server.base_url,
                "--timeout",
                "1",
            ]
        )
        == 0
    )

    raw = out.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert SENTINEL not in raw
    assert data["reachable"] is True
    assert data["degraded"] is True
    assert data["skills"] is None
    assert data["health"] == {"status": "ok", "http_status": 200, "engine": "live"}
    assert "401" in data["error"]
    assert [request["path"] for request in fake_server.requests] == [
        "/health",
        "/api/skills/list",
    ]


def test_live_smoke_redacts_token_if_upstream_echoes_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    fake_server.responses["/health"] = (
        200,
        {"status": "ok", "engine": "live", "echo": SENTINEL},
    )
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [
                {
                    "slug": "echo",
                    "name": f"echo-{SENTINEL}",
                    "description": "",
                    "scope": "builtin",
                }
            ]
        },
    )
    out = tmp_path / "live-smoke-echo.json"

    assert cli.main(["live-smoke", "--out", str(out), "--base-url", fake_server.base_url]) == 0
    raw = out.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert SENTINEL not in raw
    # health 摘要把 echo 字段整个丢弃；catalog 样本里回显的令牌被递归脱敏。
    assert data["health"] == {"status": "ok", "http_status": 200, "engine": "live"}
    assert "echo" not in data["health"]
    assert data["skills"]["count"] == 1
    assert data["skills"]["http_status"] == 200
    assert data["skills"]["sample"][0]["name"] == "echo-[REDACTED]"


def test_live_smoke_unreachable_records_reachable_false(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("PILOTDECK_TOKEN", raising=False)
    out = tmp_path / "live-smoke-unreachable.json"

    assert (
        cli.main(
            [
                "live-smoke",
                "--out",
                str(out),
                "--base-url",
                _unused_local_url(),
                "--timeout",
                "0.2",
            ]
        )
        == 1
    )

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema"] == LIVE_SMOKE_SCHEMA
    assert data["base_url"].startswith("http://127.0.0.1:")
    assert data["reachable"] is False
    assert data["degraded"] is True
    assert data["health"] is None
    assert data["skills"] is None
    assert isinstance(data["error"], str) and data["error"]
    assert isinstance(data["note"], str) and data["note"]


def test_live_smoke_health_non_2xx_is_unreachable_and_skips_catalog(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    fake_server.responses["/health"] = (503, {"error": "down"})
    out = tmp_path / "live-smoke-health-down.json"

    assert (
        cli.main(
            [
                "live-smoke",
                "--out",
                str(out),
                "--base-url",
                fake_server.base_url,
                "--timeout",
                "1",
            ]
        )
        == 1
    )

    raw = out.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert SENTINEL not in raw
    assert data["reachable"] is False
    assert data["degraded"] is True
    assert data["health"] is None
    assert data["skills"] is None
    assert "503" in data["error"]
    # Health failed → catalog is never attempted, even though a token is present.
    assert [request["path"] for request in fake_server.requests] == ["/health"]


def test_live_smoke_sample_uses_shared_normalizer_name_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_server: _FakePilotDeckServer,
) -> None:
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    fake_server.responses["/health"] = (200, {"status": "ok", "engine": "live"})
    fake_server.responses["/api/skills/list"] = (
        200,
        {
            "items": [
                {
                    "slug": "bare",
                    "description": "D",
                    "raw": {"path": "/Users/PRIVATE-SENTINEL/bare"},
                },
                {"slug": "", "name": "dropped"},
            ]
        },
    )
    out = tmp_path / "live-smoke.json"

    report = run_live_smoke(out, base_url=fake_server.base_url, timeout=1)

    # 与 upstream/adapter 共用的 public_skill：缺 name 回退 slug、缺 scope 空串、
    # 非白名单原始字段丢弃（修复 S3 前 cli 样本 name 不回退的值漂移）。
    assert report["skills"]["sample"] == [
        {"slug": "bare", "name": "bare", "description": "D", "scope": ""}
    ]
    assert report["skills"]["count"] == 1
    assert "PRIVATE-SENTINEL" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "base_url",
    [
        "https://example.com:3001",
        "http://example.com:3001",
        "http://user:{secret}@127.0.0.1:3001",
        "http://127.0.0.1:3001/?token={secret}",
        "http://127.0.0.1:3001/#{secret}",
    ],
)
def test_live_smoke_cli_rejects_invalid_base_url_gracefully_without_echo(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    base_url: str,
) -> None:
    secret = "synthetic-credential-sentinel-9d2f"
    monkeypatch.setenv("PILOTDECK_TOKEN", SENTINEL)
    out = tmp_path / "live-smoke-invalid.json"

    code = cli.main(
        [
            "live-smoke",
            "--out",
            str(out),
            "--base-url",
            base_url.format(secret=secret),
            "--timeout",
            "0.2",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "live-smoke:" in captured.err
    assert "base_url" in captured.err
    assert secret not in captured.err + captured.out
    assert SENTINEL not in captured.err + captured.out
    assert "Traceback" not in captured.err
    assert not out.exists()
