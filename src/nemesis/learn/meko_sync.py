"""Persist learned patterns and playbooks in Meko so every future round (and every agent) can recall them.

- rta-patterns: each vetted pattern is a memory (memory_add), then promoted (memory_promote, one-way) into the
  datapack's shared knowledge base, so it becomes collective memory reachable by hybrid search.
- rta-playbooks: one markdown playbook per attack family, uploaded to the knowledge base (presigned upload).
- At the start of a run, promoted patterns are pulled back (memory_get_all promoted=True); on a pattern hit the
  coordinator cites the matching playbook passage via knowledgebase_search (capped per run).
Only patterns that passed the gate AND the regression replay are pushed, because promotion cannot be undone.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path

from ..blue.patterns import Pattern, pattern_from_text
from ..memory.meko import MekoClient, MekoError, _find_id, _find_list

AGENT = "postmortem"


def push_patterns(client: MekoClient, pack_id: str, patterns: list[Pattern]) -> dict:
    if not patterns:
        return {"added": 0, "promoted": 0}
    conv = client.bootstrap_conversation(AGENT, "postmortem: promote vetted attack patterns")
    ids = []
    for p in patterns:
        res = client.call("memory_add", {"text": p.to_text(), "conversation_id": conv, "agent_id": AGENT,
                                         "metadata": json.dumps(p.to_dict()), "datapack_id": pack_id})
        mid = _find_id(res)
        if mid:
            ids.append(mid)
    promoted = 0
    if ids:
        res = client.call("memory_promote", {"memory_ids": ids, "conversation_id": conv, "agent_id": AGENT,
                                             "datapack_id": pack_id})
        promoted = len(ids) if not (isinstance(res, dict) and res.get("error")) else 0
    return {"added": len(ids), "promoted": promoted}


def pull_patterns(client: MekoClient, pack_id: str, max_pages: int = 3) -> list[Pattern]:
    conv = client.bootstrap_conversation("nemesis-blue", "load learned patterns")
    out: dict[str, Pattern] = {}
    for page in range(1, max_pages + 1):
        res = client.call("memory_get_all", {"conversation_id": conv, "promoted": True, "page": page,
                                             "page_size": 100, "datapack_id": pack_id})
        items = _find_list(res)
        for it in items:
            text = (it.get("memory") or it.get("data") or it.get("text") or it.get("content") or "") if isinstance(it, dict) else str(it)
            p = pattern_from_text(text)
            if p:
                out[p.id] = p
        if len(items) < 100:
            break
    return list(out.values())


def upload_playbooks(client: MekoClient, pack_id: str, files: list[Path]) -> list[dict]:
    import httpx2 as httpx  # the MCP SDK ships the maintained httpx fork
    conv = client.bootstrap_conversation(AGENT, "upload playbooks")
    results = []
    for f in files:
        data = f.read_bytes()
        up = client.call("knowledgebase_upload_document", {
            "conversation_id": conv, "datapack_id": pack_id, "filename": f.name, "size": len(data),
            "content_hash": hashlib.sha256(data).hexdigest(),
            "content_head_base64": base64.b64encode(data[:3072]).decode(), "agent_id": AGENT})
        if not isinstance(up, dict) or not up.get("url"):
            results.append({"file": f.name, "error": str(up)[:200]})
            continue
        if up.get("fields"):
            r = httpx.post(up["url"], data=up["fields"], files={"file": (f.name, data)}, timeout=60)
        else:
            r = httpx.request((up.get("method") or "PUT").upper(), up["url"], content=data,
                              headers=up.get("headers") or {}, timeout=60)
        results.append({"file": f.name, "http": r.status_code, "key": up.get("key") or up.get("document_key")})
    # one status check per document after a short wait (no polling loops)
    time.sleep(15)
    for r in results:
        if r.get("key"):
            st = client.call("knowledgebase_document_status", {"conversation_id": conv, "datapack_id": pack_id,
                                                               "document_key": r["key"]})
            r["state"] = st.get("state") if isinstance(st, dict) else str(st)[:80]
    return results


class PlaybookLookup:
    """On a pattern hit, cite the best-matching playbook passage (hybrid search). Capped per run; cached."""

    def __init__(self, client: MekoClient, pack_id: str, budget, cap: int = 10):
        self.client, self.pack_id, self.budget, self.cap = client, pack_id, budget, cap
        self.used = 0
        self.cache: dict[str, str | None] = {}
        self.conv: str | None = None

    def __call__(self, p: Pattern) -> str | None:
        if p.id in self.cache:
            return self.cache[p.id]
        if self.used >= self.cap:
            return None
        self.used += 1
        self.budget.charge_meko("knowledgebase_search")
        try:
            if self.conv is None:
                self.conv = self.client.bootstrap_conversation("coordinator", "playbook lookups")
            res = self.client.call("knowledgebase_search", {
                "conversation_id": self.conv, "datapack_id": self.pack_id, "limit": 1,
                "query": f"playbook {p.family_hint.replace('_', ' ')}: {' then '.join(p.prefix)} next {p.next}"})
        except MekoError:
            self.budget.meko_failures["knowledgebase_search"] += 1
            self.cache[p.id] = None
            return None
        hits = _find_list(res)
        cite = None
        if hits and isinstance(hits[0], dict):
            h = hits[0]
            cite = f"kb:{h.get('id', '?')} ({h.get('match_type', '?')}) " + (h.get("chunk_text") or "")[:160].replace("\n", " ")
        self.cache[p.id] = cite
        return cite
