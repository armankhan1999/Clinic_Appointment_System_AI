import json, re, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
rows = []
for e in doc["epics"]:
    for s in e["stories"]:
        t = " ".join(a["given"]+" "+a["when"]+" "+a["then"] for a in s["acceptance"]).lower()
        miss = []
        if not re.search(r"tenant [ab]\b|isolation|own data|tenant.s own|another tenant|other tenant|\brls\b|same tenant|their tenant|one tenant|tenant scope|crosses tenants|patient.s tenant", t): miss.append("isolation")
        if not re.search(r"audit|append-only|security event", t): miss.append("audit")
        if "FE" in s["layers"] and not re.search(r"axe-core|keyboard|contrast", t): miss.append("a11y")
        if "FE" in s["layers"] and not re.search(r"hindi|language", t): miss.append("lang")
        if set(s["layers"]) & {"INT","AI"} and not re.search(r"time(s)? out|timeout|does not answer|unavailable|fails|5xx|health check", t): miss.append("ext-failure")
        if miss: rows.append((s["id"], s["layers"], miss))
for r in rows: print(r)
print(len(rows), "stories with gaps")
