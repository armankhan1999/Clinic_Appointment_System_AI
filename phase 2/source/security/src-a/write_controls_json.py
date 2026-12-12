"""Write ../controls.json from controls_data.C (ids are stable: append only, never renumber)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from controls_data import C  # noqa: E402

TYPES = {"P": "preventive", "D": "detective", "C": "corrective"}
WHERE = {"edge": "edge", "app": "app", "app (gateway)": "app", "db": "db", "infra": "infra", "process": "process",
         "ci": "infra"}


KEY_VALUES = {
    "CTL-07": "Staff MFA: a passkey, or a password plus email OTP; no TOTP and no SMS (the Cognito DR replica cannot verify "
              "TOTP); 5 wrong codes block sign-in for 15 minutes (P3-S02)",
    "CTL-09": "Staff session 60 min idle, 12 h absolute; revocation effective within 60 s (NFR-SEC-2)",
    "CTL-10": "Step-up: fresh MFA within the last 5 minutes before high-risk actions, else 401 STEP_UP_REQUIRED (backlog step_up_required) "
              "(P3-S09; same window as E15-S02 and E21-S02-AC1)",
    "CTL-11": "Offboarding within 60 s; dormant staff accounts suspended after 90 days without sign-in (P3-S07-AC4)",
    "CTL-13": "Patient OTP (every patient OTP): 6 digits, valid 5 minutes, 3 wrong attempts per code, then new codes "
              "blocked for 15 minutes, at most 5 codes per number per hour (P8-S03-AC2); patient session 30 min idle "
              "(P8-S03-AC3), 2 h absolute",
    "CTL-14": "Operator grant: at most 2 hours, read-only by default, second-operator approval; write needs the tenant's "
              "chain admin (P3-S08)",
    "CTL-15": "Another tenant's object, or another branch's or department's object outside the caller's scope: 404; "
              "a role lacking the permission: 403",
    "CTL-39": "Patient and account-holder phones stored as phone_ct (AES-256-GCM, tenant key), phone_bidx (per-tenant "
              "HMAC blind index) and phone_last4; never in plain text (E06-S01-AC4; HLD 8.4)",
    "CTL-56": "Presigned document URL 5 minutes (P8-S05-AC1); document-access grant after a document OTP 10 minutes "
              "for that one document; prescription links expire after 7 days (E15-S04)",
}


def main() -> None:
    out = []
    for cid, _group, name, _what, typ, where, _test, built in C:
        types = [TYPES[t.strip()] for t in typ.split(",")]
        wheres: list[str] = []
        for w in where.split(","):
            key = w.strip().lower()
            mapped = WHERE[key]
            if mapped not in wheres:
                wheres.append(mapped)
        out.append({
            "id": cid,
            "name": name,
            "type": types[0],
            "types": types,
            "where": wheres[0],
            "where_all": wheres,
            "epics": built,
            "anchor": f"SlotSense-AI-Phase-2-Security-Architecture.html#{cid}",
        })
        if cid in KEY_VALUES:
            out[-1]["key_values"] = KEY_VALUES[cid]
    ids = [c["id"] for c in out]
    assert ids == [f"CTL-{i:02d}" for i in range(1, len(ids) + 1)], "control ids must be contiguous"
    path = Path(__file__).parent.parent / "controls.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {path.name}: {len(out)} controls")


if __name__ == "__main__":
    main()
