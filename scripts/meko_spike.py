"""Phase 0 Meko spike. Run:  python scripts/meko_spike.py

1. Ensures rta-sandbox and rta-signals exist (looked up by name first; created only if missing, never deleted).
2. In rta-sandbox: writes 3 signals from 3 agents, checks read-after-write, verbatim text survival, cross-agent
   recall, run scoping, get_by_id, a trace turn with reasoning/plan, token tracking, a KB document with hybrid
   search, context_search and self-learning status.
Hard cap of ~30 Meko calls. Search calls are never retried. Raw responses go to data/runs/spike-<ts>.json.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import time
from pathlib import Path

import httpx2 as httpx  # the MCP SDK ships the maintained httpx fork

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nemesis.config import DATAPACKS, Settings  # noqa: E402
from nemesis.memory.base import SignalRecord  # noqa: E402
from nemesis.memory.meko import MekoClient, MekoError, _find_id, _find_list  # noqa: E402

MAX_CALLS = 30
calls = 0
log: dict = {}


def call(c: MekoClient, tool: str, args: dict, key: str | None = None):
    global calls
    if calls >= MAX_CALLS:
        raise SystemExit(f"spike call cap {MAX_CALLS} reached")
    calls += 1
    t = time.time()
    try:
        res = c.call(tool, args)
    except MekoError as exc:
        res = {"_error": str(exc)}
    log.setdefault(key or tool, []).append({"args": {k: v for k, v in args.items() if k != "content_head_base64"},
                                            "ms": int((time.time() - t) * 1000), "res": res})
    return res


def short(x, n=300) -> str:
    return json.dumps(x, default=str)[:n]


def ensure_pack(c, conv, name, description) -> str:
    res = call(c, "datapack_list", {"conversation_id": conv, "query": name}, f"list:{name}")
    for p in (res if isinstance(res, list) else _find_list(res)):
        if isinstance(p, dict) and (p.get("datapack_name") or p.get("name")) == name:
            print(f"  {name}: exists ({p.get('datapack_id')})")
            return str(p.get("datapack_id") or p.get("id"))
    res = call(c, "datapack_create", {"name": name, "description": description, "conversation_id": conv}, f"create:{name}")
    pid = (res.get("datapack_id") if isinstance(res, dict) else None) or _find_id(res)
    print(f"  {name}: created -> {pid}   raw={short(res, 200)}")
    if not pid:
        raise SystemExit("datapack_create returned no id; see log")
    return pid


def main() -> None:
    s = Settings()
    c = MekoClient(s.meko_url, s.meko_api_key)
    ts = time.strftime("%Y%m%d-%H%M%S")
    try:
        setup = _find_id(call(c, "conversation_create", {"agent_id": "nemesis-setup", "title": "nemesis spike setup"}))
        print("1. datapacks")
        sandbox = ensure_pack(c, setup, DATAPACKS["sandbox"], "Remember the Attacker: scratch space for API experiments.")
        ensure_pack(c, setup, DATAPACKS["signals"], "Remember the Attacker: live risk signals and decision traces "
                    "written by blue-team fraud-detection agents (login, device, txn, support, coordinator).")
        P = {"datapack_id": sandbox}

        print("2. run conversation + 3 signals from 3 agents")
        run_id = f"spike-{ts}"
        conv = _find_id(call(c, "conversation_create", {**P, "agent_id": "nemesis-blue", "title": f"run {run_id}",
                                                        "run_id": run_id, "session_id": run_id}))
        sigs = [
            SignalRecord("login-agent", "acct-042", "dev-aaaa1111", "185.10.0.7", "login", "login_success", 0.45,
                         "login_unknown_device", 2, 100, 1, "login from unknown device and ip", run_id),
            SignalRecord("device-agent", "acct-042", "dev-aaaa1111", "185.10.0.7", "device", "new_device", 0.55,
                         "new_device_enrolled", 3, 104, 2, "device enrolled from unknown ip; corroborated_by_login", run_id),
            SignalRecord("support-agent", "acct-042", "dev-aaaa1111", "185.10.0.9", "support", "contact_change", 0.70,
                         "contact_change", 4, 140, 3, "contact change from unknown device; corroborated_by_device+login", run_id),
        ]
        ids = []
        t_write = time.time()
        for sg in sigs:
            res = call(c, "memory_add", {**P, "text": sg.to_text(), "conversation_id": conv, "agent_id": sg.agent_id,
                                         "run_id": run_id, "metadata": json.dumps(sg.metadata())}, "memory_add")
            ids.append(_find_id(res))
            print(f"   add {sg.agent_id}: id={ids[-1]} raw={short(res, 160)}")

        print("3. read-after-write (cross-agent search scoped to run conversation)")
        found, attempts = [], 0
        for wait in (0, 5, 15):
            time.sleep(max(0, t_write + wait - time.time()))
            attempts += 1
            res = call(c, "memory_search", {**P, "query": "account=acct-042 device=dev-aaaa1111", "limit": 10,
                                            "conversation_id": conv, "run_id": conv, "agent_id": "coordinator"},
                       "memory_search")
            items = _find_list(res)
            found = [it for it in items if isinstance(it, dict)]
            print(f"   +{int(time.time() - t_write)}s: {len(found)} hits; agents="
                  f"{sorted({str(it.get('agent_id') or (it.get('metadata') or {}).get('agent_id')) for it in found})}")
            if len(found) >= 3:
                break
        log["read_after_write"] = {"seconds": round(time.time() - t_write, 1), "hits": len(found), "searches": attempts}

        print("4. verbatim text survival")
        parsed = 0
        for it in found:
            txt = it.get("memory") or it.get("text") or it.get("content") or ""
            ok = SignalRecord.from_text(txt) is not None
            parsed += ok
            print(f"   parse={'OK ' if ok else 'NO '} {txt[:150]!r}")
        log["parsed"] = f"{parsed}/{len(found)}"
        if found:
            print(f"   keys in a hit: {sorted(found[0].keys())}")

        print("5. run scoping: same query scoped to a different conversation")
        other = _find_id(call(c, "conversation_create", {**P, "agent_id": "nemesis-blue", "title": "spike other run"}))
        res = call(c, "memory_search", {**P, "query": "account=acct-042 device=dev-aaaa1111", "limit": 10,
                                        "conversation_id": other, "run_id": other}, "memory_search_other_run")
        print(f"   hits in other run: {len(_find_list(res))}  (want 0)")

        print("6. get_by_id")
        if ids and ids[0]:
            res = call(c, "memory_get_by_id", {**P, "memory_id": ids[0], "conversation_id": conv, "agent_id": "login-agent"})
            print(f"   {short(res, 250)}")

        print("7. decision trace turn + token usage")
        case = _find_id(call(c, "conversation_create", {**P, "agent_id": "coordinator", "title": f"Case acct-042 ({run_id})",
                                                        "session_id": f"{run_id}:acct-042"}))
        res = call(c, "conversation_add_message", {
            **P, "conversation_id": case, "agent_id": "coordinator",
            "input": "t=140 seq=3 contact_change acct=acct-042 device=dev-aaaa1111 ip=185.10.0.9",
            "output": json.dumps({"decision": "block", "risk": 0.87, "stage": 4, "evidence_ids": ids}),
            "reasoning": "Three channels flagged the same unknown device within 40 minutes; contact change means a "
                         "step-up OTP would reach the attacker, so the account is locked.",
            "plan": "stage 4 (recovery abuse); expected next: new payee + tiny payment; action: block"})
        msg_id = _find_id(res)
        print(f"   add_message: {short(res, 200)}")
        res = call(c, "track_token_usage", {**P, "conversation_id": case, "name": "LLM Response",
                                            "model": "openai.gpt-oss-120b-1:0", "input_tokens": 1800,
                                            "output_tokens": 350, "total_tokens": 2150,
                                            **({"message_id": msg_id} if msg_id else {})})
        print(f"   track_token_usage: {short(res, 200)}")

        print("8. knowledge base: upload playbook, poll, hybrid search")
        doc = (ROOT / "docs" / "spike_playbook.md")
        doc.write_text("# Playbook: channel hopping takeover\n\nSignals: support ticket asking which email is "
                       "registered; login from a new device; device enrolment; ticket asking to change the mobile "
                       "number; contact change; new payee; tiny test payment; large transfer.\n\nResponse: step-up "
                       "before the contact change. After a suspicious contact change, block: an OTP would reach the "
                       "attacker.\n", encoding="utf-8")
        data = doc.read_bytes()
        res = call(c, "knowledgebase_upload_document", {**P, "conversation_id": conv, "filename": doc.name,
                                                       "size": len(data), "content_hash": hashlib.sha256(data).hexdigest(),
                                                       "content_head_base64": base64.b64encode(data[:3072]).decode()})
        print(f"   upload request: {short(res, 300)}")
        up = res if isinstance(res, dict) else {}
        url = up.get("upload_url") or up.get("url") or up.get("presigned_url")
        key = up.get("key") or up.get("document_key")
        if url:
            method = (up.get("method") or "PUT").upper()
            headers = up.get("headers") or {}
            r = httpx.request(method, url, content=data, headers=headers, timeout=60) if not up.get("fields") else \
                httpx.post(url, data=up["fields"], files={"file": (doc.name, data)}, timeout=60)
            print(f"   S3 {method}: HTTP {r.status_code}")
            state = None
            for _ in range(4):
                time.sleep(12)
                st = call(c, "knowledgebase_document_status", {**P, "conversation_id": conv, "document_key": key})
                state = (st or {}).get("state") if isinstance(st, dict) else st
                print(f"   status: {short(st, 160)}")
                if str(state).lower() in ("indexed", "ready", "completed", "complete", "failed", "error", "done"):
                    break
        res = call(c, "knowledgebase_search", {**P, "conversation_id": conv, "query": "what to do after a contact change", "limit": 3})
        print(f"   kb search: {short(res, 400)}")

        print("9. context_search (memory + KB + conversations in one call)")
        res = call(c, "context_search", {**P, "conversation_id": conv, "query": "acct-042 contact change", "limit": 3})
        print(f"   {short(res, 500)}")

        print("10. self-learning status")
        res = call(c, "selflearning_status", {**P, "conversation_id": conv})
        print(f"   {short(res, 400)}")
    finally:
        out = ROOT / "data" / "runs" / f"spike-{ts}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
        print(f"\nMeko calls used: {calls}. Raw log: {out}")
        c.close()


if __name__ == "__main__":
    main()
