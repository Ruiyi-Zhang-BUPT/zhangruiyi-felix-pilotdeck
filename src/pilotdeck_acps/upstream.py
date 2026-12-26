"""PilotDeck 上游边界：本机只读 HTTP API 与确定性降级桩。

只做“读”：健康检查与技能目录查询，不写回、不解析 SKILL.md。
HTTP 访问只允许 loopback 的 ``base_url``（``127.0.0.1`` / ``localhost`` / ``::1``，
默认本机 127.0.0.1:3001）；非 http scheme、非 loopback 主机、userinfo、query 与
fragment 一律拒绝。HTTP 重定向不跟随（3xx 视为失败），也不走环境代理，Bearer 不会
随重定向或代理离开本机。

令牌只从环境变量 ``PILOTDECK_TOKEN`` 读取（空串视为无），只放进目录调用
（``POST /api/skills/list``）的 ``Authorization`` 请求头；绝不进入返回值、异常消息
或日志。归一化后的技能条目只保留 ``slug/name/description/scope``，上游响应中的
绝对路径、mtime 与 raw 字段一律丢弃。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable
from urllib import error, request
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_BASE_URL",
    "TOKEN_ENV",
    "HttpPilotDeck",
    "PilotDeckUnavailable",
    "PilotDeckUpstream",
    "StubPilotDeck",
    "public_skill",
]

DEFAULT_BASE_URL = "http://127.0.0.1:3001"
TOKEN_ENV = "PILOTDECK_TOKEN"

_SKILL_FIELDS = ("slug", "name", "description", "scope")
_SCOPE_GROUPS = ("builtin", "user", "project")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_HELP = (
    "PilotDeck base_url must be an http loopback URL (127.0.0.1, localhost, or ::1)"
)

#: 确定性合成技能（验收数据，不是对本机真实目录的复制）。
_STUB_SKILLS: tuple[dict[str, str], ...] = (
    {
        "slug": "audio-transcription",
        "name": "Audio Transcription",
        "description": "Transcribe audio files into timestamped text.",
        "scope": "builtin",
    },
    {
        "slug": "code-review",
        "name": "Code Review",
        "description": "Review code changes for correctness, clarity, and risk.",
        "scope": "builtin",
    },
    {
        "slug": "data-analysis",
        "name": "Data Analysis",
        "description": "Analyze tabular data and summarize the findings.",
        "scope": "builtin",
    },
    {
        "slug": "document-writer",
        "name": "Document Writer",
        "description": "Draft and edit structured documents.",
        "scope": "builtin",
    },
    {
        "slug": "test-runner",
        "name": "Test Runner",
        "description": "Run the test suite and summarize failures.",
        "scope": "builtin",
    },
)


class PilotDeckUnavailable(RuntimeError):
    """PilotDeck 本机服务不可达、返回非 2xx 或响应无法解析。"""


@runtime_checkable
class PilotDeckUpstream(Protocol):
    """侧车依赖的上游能力面（健康检查 + 技能目录）。"""

    def health(self) -> dict[str, Any]:
        """返回 PilotDeck 服务健康信息。"""
        ...

    def list_skills(self, query: str = "", limit: int = 20) -> dict[str, Any]:
        """返回归一化技能目录 ``{"count", "items", "engine"}``。"""
        ...


class StubPilotDeck:
    """确定性降级桩：不触网、不读盘，证据中必须标 ``engine="stub"``。

    ``calls`` 按调用顺序记录 ``(方法名, 参数字典)``：
    ``("health", {})`` 与 ``("list_skills", {"query": query, "limit": limit})``。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def health(self) -> dict[str, Any]:
        self.calls.append(("health", {}))
        return {"status": "ok", "engine": "stub"}

    def list_skills(self, query: str = "", limit: int = 20) -> dict[str, Any]:
        self.calls.append(("list_skills", {"query": query, "limit": limit}))
        needle = (query or "").casefold()
        matched = [
            dict(skill)
            for skill in _STUB_SKILLS
            if not needle
            or any(
                needle in skill[field].casefold()
                for field in ("slug", "name", "description")
            )
        ]
        items = matched[: max(int(limit), 0)]
        return {"count": len(items), "items": items, "engine": "stub"}


class HttpPilotDeck:
    """只读访问 PilotDeck 本机 HTTP API（``GET /health`` 与 ``POST /api/skills/list``）。

    ``base_url`` 只允许 http 的 loopback 主机（127.0.0.1 / localhost / ::1，端口任意）；
    userinfo、query、fragment 与其他 scheme/host 都会在构造时抛 ``ValueError``（消息不
    回显 URL 或凭据）。令牌唯一来源是环境变量 ``PILOTDECK_TOKEN``，没有构造参数。
    请求不跟随 3xx 重定向、不走环境代理。
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 10,
    ) -> None:
        self.base_url = _loopback_base_url(base_url)
        self.timeout = timeout
        token = (os.environ.get(TOKEN_ENV) or "").strip()
        self._token: str | None = token or None
        # No redirect handler: a 302 is an error, never a follow-up request.
        # Empty ProxyHandler: never send the bearer through an environment proxy.
        self._opener = request.build_opener(
            request.ProxyHandler({}), _NoRedirectHandler()
        )

    def health(self) -> dict[str, Any]:
        """``GET /health``；成功返回解析后的 JSON 对象。"""
        return self._request_json("GET", "/health")

    def list_skills(self, query: str = "", limit: int = 20) -> dict[str, Any]:
        """``POST /api/skills/list`` 并归一化为 ``{"count","items","engine":"live"}``。

        优先使用响应中的 ``items``（即使为空列表，也代表本次查询结果）；
        仅当 ``items`` 缺失或不是列表时，回退拼接 ``builtin`` + ``user`` + ``project``。
        条目只保留 ``slug/name/description/scope``，``count`` 为本次返回条数。
        """
        payload = self._request_json(
            "POST",
            "/api/skills/list",
            body={"query": query, "limit": limit},
            authenticated=True,
        )

        items: list[dict[str, str]] = []
        raw_items = payload.get("items")
        if isinstance(raw_items, list):
            for raw in raw_items:
                skill = public_skill(raw)
                if skill is not None:
                    items.append(skill)
        else:
            for scope in _SCOPE_GROUPS:
                group = payload.get(scope)
                if not isinstance(group, list):
                    continue
                for raw in group:
                    skill = public_skill(raw, default_scope=scope)
                    if skill is not None:
                        items.append(skill)

        items = items[: max(int(limit), 0)]
        return {"count": len(items), "items": items, "engine": "live"}

    # ------------------------------------------------------------- 内部 HTTP

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        authenticated: bool = False,
    ) -> dict[str, Any]:
        """发一次 JSON 请求；任何失败都转成不含令牌的 ``PilotDeckUnavailable``。"""
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if authenticated and self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        http_request = request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(http_request, timeout=self.timeout) as response:
                raw = response.read()
        except error.HTTPError as exc:
            # 只报方法/路径/状态码：不读响应体，也不回显请求头。
            raise PilotDeckUnavailable(
                f"PilotDeck {method} {path} failed: HTTP {exc.code}"
            ) from None
        except Exception as exc:  # URLError、超时、连接重置、非法 URL 等
            raise PilotDeckUnavailable(
                f"PilotDeck {method} {path} failed: {type(exc).__name__}"
            ) from None

        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PilotDeckUnavailable(
                f"PilotDeck {method} {path} returned invalid JSON"
            ) from None
        if not isinstance(decoded, dict):
            raise PilotDeckUnavailable(
                f"PilotDeck {method} {path} returned a non-object JSON response"
            )
        return decoded


class _NoRedirectHandler(request.HTTPRedirectHandler):
    """Refuse every 3xx instead of following it (urllib then raises HTTPError)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _loopback_base_url(base_url: str) -> str:
    """Validate ``base_url`` against the loopback-only rule; never echo its value.

    The error messages are safe to show in a CLI: they describe the rule, not the URL,
    so userinfo or a token accidentally embedded in the URL cannot leak that way.
    """
    if not isinstance(base_url, str):
        raise ValueError(_LOOPBACK_HELP)
    try:
        parts = urlsplit(base_url)
    except ValueError:
        raise ValueError(_LOOPBACK_HELP) from None
    if parts.scheme != "http" or parts.hostname not in _LOOPBACK_HOSTS:
        raise ValueError(_LOOPBACK_HELP)
    if parts.username is not None or parts.password is not None:
        raise ValueError("PilotDeck base_url must not include userinfo")
    if parts.query or parts.fragment:
        raise ValueError("PilotDeck base_url must not include a query or fragment")
    return base_url.rstrip("/")


def public_skill(raw: Any, default_scope: str = "") -> dict[str, str] | None:
    """把一条技能摘要收敛为四字段白名单；缺少非空 slug 的条目丢弃。

    ``name`` 缺失/空时回退 ``slug``；``description`` 非字符串时为 ``""``；
    ``scope`` 缺失/空时回退 ``default_scope``（默认 ``""``）。这是 upstream /
    adapter / cli 共用的唯一归一化实现。
    """
    if not isinstance(raw, Mapping):
        return None
    slug = raw.get("slug")
    if not isinstance(slug, str) or not slug:
        return None
    name = raw.get("name")
    description = raw.get("description")
    scope = raw.get("scope")
    normalized = {
        "slug": slug,
        "name": name if isinstance(name, str) and name else slug,
        "description": description if isinstance(description, str) else "",
        "scope": scope if isinstance(scope, str) and scope else default_scope,
    }
    return {field: normalized[field] for field in _SKILL_FIELDS}
