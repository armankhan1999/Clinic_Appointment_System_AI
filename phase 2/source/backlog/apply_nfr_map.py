"""Write the epic NFR links from nfr_map.json into part-b.json and part-c.json (run after build_b.py and build_c.py)."""

import json
from pathlib import Path

HERE = Path(__file__).parent
nmap = json.loads((HERE / "nfr_map.json").read_text(encoding="utf-8"))
known = {n["id"] for n in json.loads((HERE / "part-a.json").read_text(encoding="utf-8"))["nfrs"]}
for part in ("part-b.json", "part-c.json"):
    p = HERE / part
    d = json.loads(p.read_text(encoding="utf-8"))
    n = 0
    for e in d["epics"]:
        ids = nmap.get(e["id"], [])
        bad = [i for i in ids if i not in known]
        if bad:
            raise SystemExit(f"{e['id']}: unknown NFR ids {bad}")
        if ids and e.get("nfrs") != ids:
            e["nfrs"] = ids
            n += 1
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{part}: NFR links set on {n} epics")
