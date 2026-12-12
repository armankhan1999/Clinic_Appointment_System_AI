"""Shared helpers for the security-architecture fragments: reference expansion and risk scoring."""

from __future__ import annotations

import json
import re
from pathlib import Path

BACKLOG = "SlotSense-AI-Phase-2-Product-Backlog.html"
HLD = "SlotSense-AI-Phase-2-HLD.html"
NV = '<span class="pill unverified">Not verified</span>'

_BL = Path(__file__).resolve().parents[2] / "backlog"


def _backlog_ids() -> tuple[set[str], set[str], set[str]]:
    epics: set[str] = set()
    stories: set[str] = set()
    nfrs: set[str] = set()
    for f in ("part-a.json", "part-b.json", "part-c.json"):
        d = json.loads((_BL / f).read_text(encoding="utf-8"))
        nfrs |= {n["id"] for n in d.get("nfrs", [])}
        for e in d["epics"]:
            epics.add(e["id"])
            stories |= {s["id"] for s in e["stories"]}
    return epics, stories, nfrs


EPICS, STORY_IDS, NFR_IDS = _backlog_ids()
ADRS = {f"ADR-{n}" for n in range(201, 230)}

LOCAL_REF = re.compile(r"\[\[((?:TH|CTL|TB)-\d+)\]\]")
DOC_REF = re.compile(r"\{\{((?:E\d{2}|P\d)(?:-S\d{2})?|ADR-\d{3}|NFR-[A-Z0-9]+-\d+)\}\}")


def expand(text: str, known: set[str], missing: list[str]) -> str:
    def local(m: re.Match[str]) -> str:
        rid = m.group(1)
        if rid not in known:
            missing.append(rid)
        return f'<a href="#{rid}">{rid}</a>'

    def doc(m: re.Match[str]) -> str:
        rid = m.group(1)
        if rid in EPICS or rid in STORY_IDS or rid in NFR_IDS:
            return f'<a href="{BACKLOG}#{rid}">{rid}</a>'
        if rid in ADRS:
            return f'<a href="{HLD}#{rid}">{rid}</a>'
        missing.append(rid)
        return rid

    text = LOCAL_REF.sub(local, text)
    text = DOC_REF.sub(doc, text)
    return text.replace("!!NV!!", NV)


def band(score: int) -> tuple[str, str]:
    if score >= 20:
        return "Critical", "pill blocked"
    if score >= 10:
        return "High", "pill doing"
    if score >= 5:
        return "Medium", "pill"
    return "Low", "pill done"


def risk_cell(likelihood: int, impact: int) -> str:
    score = likelihood * impact
    name, cls = band(score)
    return f'{likelihood}&times;{impact} = {score} <span class="{cls}">{name}</span>'
