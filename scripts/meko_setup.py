"""Create the named Nemesis datapacks if missing (looked up by name first; never deleted or recreated).
Usage: python scripts/meko_setup.py patterns playbooks"""
import sys

from nemesis.config import DATAPACKS, Settings
from nemesis.memory.meko import MekoClient, _find_list

DESCRIPTIONS = {
    "patterns": "Nemesis: vetted account-takeover attack patterns learned from confirmed cases (postmortem agent). "
                "Promoted into the shared knowledge base so every blue agent can recall them.",
    "playbooks": "Nemesis: response playbooks per attack family (how to recognise it, when to step up or block).",
}

s = Settings()
c = MekoClient(s.meko_url, s.meko_api_key)
try:
    conv = c.bootstrap_conversation("nemesis-setup", "create datapacks")
    for key in sys.argv[1:]:
        name = DATAPACKS[key]
        res = c.call("datapack_list", {"conversation_id": conv, "query": name})
        found = [p for p in (res if isinstance(res, list) else _find_list(res))
                 if isinstance(p, dict) and (p.get("datapack_name") or p.get("name")) == name]
        if found:
            print(f"{name}: exists ({found[0].get('datapack_id')})")
            continue
        res = c.call("datapack_create", {"name": name, "description": DESCRIPTIONS.get(key, ""), "conversation_id": conv})
        print(f"{name}: created -> {res.get('datapack_id') if isinstance(res, dict) else res}")
finally:
    c.close()
