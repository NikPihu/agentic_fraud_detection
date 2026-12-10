"""Read-only: print required args, properties and short descriptions of selected Meko tools."""
import sys
from nemesis.config import Settings
from nemesis.memory.meko import MekoClient

names = set(sys.argv[1:])
s = Settings()
c = MekoClient(s.meko_url, s.meko_api_key)
try:
    for t in c._run(c._session.list_tools()).tools:
        if t.name in names:
            sch = t.input_schema
            print(f"\n{t.name}: required={sch.get('required')}\n  desc: {(t.description or '')[:500]!r}")
            for k, v in sch["properties"].items():
                if k not in ("conversation_id", "datapack_id"):
                    print(f"  - {k}: {v.get('type') or v.get('anyOf')} {(v.get('description') or '')[:160]!r}")
finally:
    c.close()
