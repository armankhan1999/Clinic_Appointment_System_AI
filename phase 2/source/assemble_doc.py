"""Assemble HLD, LLD or security architecture HTML from agent fragments.

Usage: python assemble_doc.py hld|lld|security [out_dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from kit import assemble, footer, page

HERE = Path(__file__).parent
DOCS = {
    "hld": dict(folders=["hld"], filename="SlotSense-AI-Phase-2-HLD.html", doc_name="High-level design",
                owner="Principal solution architect"),
    "lld": dict(folders=["lld/data", "lld/backend", "lld/frontend"], filename="SlotSense-AI-Phase-2-LLD.html",
                doc_name="Low-level design", owner="Principal engineers (database, backend and AI, frontend)"),
    "security": dict(folders=["security"], filename="SlotSense-AI-Phase-2-Security-Architecture.html",
                     doc_name="Security architecture", owner="Security engineer"),
}


def main() -> None:
    kind = sys.argv[1]
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "out"
    cfg = DOCS[kind]
    folders = [HERE / f for f in cfg["folders"]]
    body, sources, nv = assemble(folders)
    meta: dict = {}
    for f in folders:
        p = f / "meta.json"
        if p.exists():
            m = json.loads(p.read_text(encoding="utf-8"))
            for k in ("h1", "lead"):
                meta.setdefault(k, m.get(k))
    override = HERE / f"{kind}-header.json"
    if override.exists():
        meta.update(json.loads(override.read_text(encoding="utf-8")))
    html = page(
        filename=cfg["filename"], doc_name=cfg["doc_name"], h1=meta.get("h1") or cfg["doc_name"],
        lead=meta.get("lead") or "", owner=meta.get("owner") or cfg["owner"], status=meta.get("status", "Version 1, for review"),
        body=body, footer_html=footer(sources, nv),
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / cfg["filename"]).write_text(html, encoding="utf-8")
    print(f"wrote {cfg['filename']} ({len(html) // 1024} KB), {len(sources)} sources, {len(nv)} not-verified items")


if __name__ == "__main__":
    main()
