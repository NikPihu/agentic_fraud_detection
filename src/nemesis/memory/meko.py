"""Meko backend over the remote MCP endpoint.

Call policy (quota is scarce): searches are never retried (a failure = "no evidence", logged as degraded);
writes retry once on network errors only; identical searches within a round are served from a cache that
is invalidated by any write touching the same account/device/IP.

Tool argument shapes follow docs.mekodata.ai/reference/mcp-server; the Phase 0 spike verifies them and
this file is adjusted to what the live server actually returns.
"""
from __future__ import annotations

import asyncio
import json
import threading
from contextlib import AsyncExitStack
from typing import Any

from ..budget import Budget
from .base import MemoryBackend, SignalRecord

USER_AGENT = "nemesis/0.1"


class MekoError(RuntimeError):
    pass


class MekoClient:
    """A persistent MCP session driven from synchronous code via a private event loop thread."""

    def __init__(self, url: str, api_key: str):
        if not api_key:
            raise MekoError("MEKO_API_KEY is not set (put it in .env)")
        self.url, self._key = url, api_key
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._stack: AsyncExitStack | None = None
        self._session = None
        self._run(self._connect())

    def _run(self, coro, timeout: float = 60):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _connect(self):
        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        self._stack = AsyncExitStack()
        http = create_mcp_http_client(headers={"Authorization": f"Bearer {self._key}", "User-Agent": USER_AGENT})
        await self._stack.enter_async_context(http)
        streams = await self._stack.enter_async_context(streamable_http_client(self.url, http_client=http))
        read, write = streams[0], streams[1]
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()

    def list_tools(self) -> list[str]:
        res = self._run(self._session.list_tools())
        return [t.name for t in res.tools]

    def call(self, tool: str, args: dict[str, Any]) -> Any:
        res = self._run(self._session.call_tool(tool, {k: v for k, v in args.items() if v is not None}))
        if getattr(res, "isError", False):
            raise MekoError(f"{tool} failed: {_text(res)[:300]}")
        return _payload(res)

    def bootstrap_conversation(self, agent_id: str = "nemesis-setup", title: str = "nemesis setup") -> str:
        """Most Meko tools require a conversation_id; this opens one (no datapack) for admin calls."""
        cid = _find_id(self.call("conversation_create", {"agent_id": agent_id, "title": title}))
        if not cid:
            raise MekoError("conversation_create returned no id")
        return cid

    def close(self) -> None:
        try:
            if self._stack:
                self._run(self._stack.aclose(), timeout=15)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


def _text(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in (getattr(res, "content", None) or []))


def _payload(res) -> Any:
    sc = getattr(res, "structuredContent", None)
    if sc:
        return sc
    txt = _text(res)
    try:
        return json.loads(txt)
    except (json.JSONDecodeError, TypeError):
        return txt


def _find_list(obj: Any) -> list:
    """Meko responses wrap result lists under varying keys; find the first list of dicts."""
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for k in ("results", "memories", "promoted_memories", "datapacks", "items", "data", "result"):
            v = obj.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = _find_list(v)
                if inner:
                    return inner
    return []


def _find_id(obj: Any) -> str | None:
    if isinstance(obj, dict):
        for k in ("id", "memory_id", "conversation_id"):
            if isinstance(obj.get(k), (str, int)):
                return str(obj[k])
        for v in obj.values():
            r = _find_id(v)
            if r:
                return r
    if isinstance(obj, list):
        for v in obj:
            r = _find_id(v)
            if r:
                return r
    return None


class MekoMemory(MemoryBackend):
    name = "meko"

    def __init__(self, budget: Budget, run_id: str, shared: bool, client: MekoClient, datapack_id: str):
        super().__init__(budget, run_id, shared)
        self.client = client
        self.datapack_id = datapack_id
        self._cache: dict[tuple, list[SignalRecord]] = {}
        self._conversations: dict[str, str] = {}
        self.degraded: list[str] = []
        # One run conversation: every signal is written under it and searches are scoped to it with
        # memory_search(run_id=<conversation id>). Meko's own run_id is trace-only and not stored on the row.
        self.run_conv = _find_id(self._call("conversation_create", {
            "agent_id": "nemesis-blue", "title": f"run {run_id}", "run_id": run_id, "session_id": run_id,
            "metadata": json.dumps({"kind": "run", "shared": shared})}, retries=1)) or ""

    # --- helpers ---------------------------------------------------------
    def _call(self, tool: str, args: dict, retries: int = 0) -> Any:
        self.budget.charge_meko(tool)
        for attempt in range(retries + 1):
            try:
                return self.client.call(tool, {**args, "datapack_id": self.datapack_id})
            except MekoError:
                self.budget.meko_failures[tool] += 1
                raise
            except Exception as exc:  # network/transport
                self.budget.meko_failures[tool] += 1
                if attempt >= retries:
                    raise MekoError(f"{tool}: {exc}") from exc

    def _invalidate(self, sig: SignalRecord) -> None:
        for key in list(self._cache):
            if sig.account in key or sig.device in key or sig.ip in key:
                del self._cache[key]

    # --- interface -------------------------------------------------------
    def add_signal(self, sig: SignalRecord) -> str:
        res = self._call("memory_add", {
            "text": sig.to_text(), "conversation_id": self.run_conv, "agent_id": sig.agent_id,
            "run_id": self.run_id, "metadata": json.dumps(sig.metadata()),
        }, retries=1)
        sig.id = _find_id(res)
        self._invalidate(sig)
        self._journaled(sig)
        return sig.id or ""

    def search_signals(self, requester, *, account=None, device=None, ip=None, since_t=None, limit=25):
        key = (requester if not self.shared else "*", account, device, ip)
        if key in self._cache:
            self.budget.cache_hits += 1
            hits = self._cache[key]
        else:
            query = " ".join(f"{k}={v}" for k, v in (("account", account), ("device", device), ("ip", ip)) if v)
            try:
                res = self._call("memory_search", {  # cross-agent by design; private mode filters below
                    "query": query, "limit": limit, "conversation_id": self.run_conv, "run_id": self.run_conv,
                    "agent_id": requester,
                })
            except MekoError as exc:  # no retry: treat as no evidence
                self.degraded.append(str(exc)[:200])
                return []
            hits = []
            for item in _find_list(res):
                text = item.get("memory") or item.get("text") or item.get("content") or "" if isinstance(item, dict) else str(item)
                rec = SignalRecord.from_text(text, self.run_id, _find_id(item) if isinstance(item, dict) else None)
                if rec:
                    hits.append(rec)
            self._cache[key] = hits
        out = [s for s in hits
               if ((account and s.account == account) or (device and s.device == device) or (ip and s.ip == ip))
               and (since_t is None or s.t >= since_t)
               and (self.shared or s.agent_id == requester)]
        out.sort(key=lambda s: (s.t, s.seq))  # ordering is ours, not Meko's relevance ranking
        return out[-limit:]

    def get_by_id(self, memory_id):
        try:
            res = self._call("memory_get_by_id", {"memory_id": memory_id, "conversation_id": self.run_conv})
        except MekoError as exc:
            self.degraded.append(str(exc)[:200])
            return None
        text = res.get("memory") or res.get("text") if isinstance(res, dict) else str(res)
        return SignalRecord.from_text(text or "", self.run_id, memory_id)

    def _conversation(self, account: str, agent_id: str) -> str:
        if account not in self._conversations:
            res = self._call("conversation_create", {
                "agent_id": agent_id, "session_id": f"{self.run_id}:{account}",
                "title": f"Case {account} ({self.run_id})", "run_id": self.run_id,
                "metadata": json.dumps({"kind": "case", "account": account, "run": self.run_id}),
            }, retries=1)
            self._conversations[account] = _find_id(res) or ""
        return self._conversations[account]

    def append_case(self, account, agent_id, summary, decision_json, reasoning, plan):
        try:
            conv = self._conversation(account, agent_id)
            self._call("conversation_add_message", {
                "conversation_id": conv, "input": summary, "output": decision_json, "agent_id": agent_id,
                "reasoning": reasoning, "plan": [p.strip() for p in plan.split(";") if p.strip()],
            }, retries=1)
        except MekoError as exc:
            self.degraded.append(str(exc)[:200])

    def read_case(self, account):
        conv = self._conversations.get(account)
        if not conv:
            return []
        try:
            res = self._call("conversation_get", {"conversation_id": conv, "include_messages": True})
        except MekoError:
            return []
        return _find_list(res)

    def record_tokens(self, account, model, input_tokens, output_tokens):
        conv = self._conversations.get(account)
        if not conv:
            return
        try:
            self._call("track_token_usage", {
                "conversation_id": conv, "name": "blue-decision", "model": model, "input_tokens": input_tokens,
                "output_tokens": output_tokens, "total_tokens": input_tokens + output_tokens,
            })
        except MekoError as exc:
            self.degraded.append(str(exc)[:200])

    def close(self):
        self.client.close()
