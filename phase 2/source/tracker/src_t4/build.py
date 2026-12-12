"""Build tracker/tasks-t4.json from the epic modules, plus a names sidecar for the validator and report.

Run from this folder: python build.py
"""

import json

import common
import e09
import e10
import e11
import e12


def main() -> None:
    for module in (e09, e10, e11, e12):
        module.build()
    out = {"part": common.PART, "tasks": common.TASKS}
    (common.SP / "tracker" / "tasks-t4.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    names = {
        "used": {k: sorted(map(list, v)) if k == "endpoints" else sorted(v) for k, v in common.USED.items()},
        "new": common.NEW,
        "judgements": common.JUDGEMENTS,
        "findings": common.FINDINGS,
        "doc_required": sorted(common.DOC_REQUIRED),
    }
    (common.SP / "tracker" / "src_t4" / "_names.json").write_text(
        json.dumps(names, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(common.TASKS)} tasks for {len(common.STORIES)} stories")


if __name__ == "__main__":
    main()
