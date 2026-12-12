"""Shared page shell for the Phase 2 HTML documents (head, header, document nav, TOC, footer)."""

from __future__ import annotations

import html
import re
from pathlib import Path

HERE = Path(__file__).parent
TEMPLATE = (HERE / "doc-template.html").read_text(encoding="utf-8")
ICON = re.search(r'<link rel="icon"[^>]*>', TEMPLATE).group(0)  # type: ignore[union-attr]
STYLE = "\n" + (HERE / "doc-kit.css").read_text(encoding="utf-8").strip() + "\n"
MARK = re.search(r'<svg class="brand-mark".*?</svg>', TEMPLATE, re.S).group(0)  # type: ignore[union-attr]

DOCS = [
    ("index.html", "All Phase 2 documents"),
    ("SlotSense-AI-Phase-2-BRD.html", "BRD"),
    ("SlotSense-AI-Phase-2-Product-Backlog.html", "Product backlog"),
    ("SlotSense-AI-Phase-2-HLD.html", "High-level design"),
    ("SlotSense-AI-Phase-2-LLD.html", "Low-level design"),
    ("SlotSense-AI-Phase-2-Security-Architecture.html", "Security architecture"),
    ("SlotSense-AI-Phase-2-Task-Tracker.html", "Task tracker"),
]

DATE = "12 December 2026"


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def inline(s: str) -> str:
    """Plain text with `code` spans and a leading 'Not verified:' flag -> safe HTML."""
    out = esc(s)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"(^|(?<=\. ))Not verified:", r'<span class="pill unverified">Not verified</span>', out)
    return out


def toc_from(body: str) -> str:
    items: list[tuple[str, str, list[tuple[str, str]]]] = []
    for m in re.finditer(r'<h([23])\s+id="([^"]+)"[^>]*>(.*?)</h\1>', body, re.S):
        level, hid, text = m.group(1), m.group(2), re.sub(r"<[^>]+>", "", m.group(3)).strip()
        if level == "2":
            target = hid[:-2] if hid.endswith("-h") else hid
            items.append((target, text, []))
        elif items:
            items[-1][2].append((hid, text))
    parts = ['<nav class="toc" aria-label="Contents">', "<h2>Contents</h2>", "<ol>"]
    for target, text, subs in items:
        parts.append(f'<li><a href="#{esc(target)}">{esc(text)}</a>')
        if subs:
            parts.append("<ol>")
            parts.extend(f'<li><a href="#{esc(h)}">{esc(t)}</a></li>' for h, t in subs)
            parts.append("</ol>")
        parts.append("</li>")
    parts += ["</ol>", "</nav>"]
    return "\n".join(parts)


TOC_SCRIPT = """<script>
(() => {
  const toc = document.querySelector('nav.toc');
  if (!toc) return;
  const pairs = [...toc.querySelectorAll('a[href^="#"]')]
    .map(a => [document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1))), a])
    .filter(([el]) => el);
  let current = null, queued = false;
  const update = () => {
    queued = false;
    let hit = null;
    for (const [el, a] of pairs) { if (el.getBoundingClientRect().top <= 140) hit = a; else break; }
    if (hit === current) return;
    if (current) current.removeAttribute('aria-current');
    if (hit) {
      hit.setAttribute('aria-current', 'location');
      if (getComputedStyle(toc).position === 'sticky') {
        const r = hit.getBoundingClientRect(), t = toc.getBoundingClientRect();
        if (r.top < t.top + 24 || r.bottom > t.bottom - 24) toc.scrollTop += r.top - t.top - t.height / 3;
      }
    }
    current = hit;
  };
  addEventListener('scroll', () => { if (!queued) { queued = true; requestAnimationFrame(update); } }, { passive: true });
  update();
})();
</script>"""


def page(*, filename: str, doc_name: str, h1: str, lead: str, owner: str, status: str, body: str,
         footer_html: str, extra_css: str = "", script: str = "", toc: bool = True,
         applies: str = "Phase 2, branch dev") -> str:
    nav = "\n".join(
        f'<a href="{f}"{" aria-current=\"page\"" if f == filename else ""}>{esc(label)}</a>' for f, label in DOCS
    )
    layout_open = '<div class="wrap layout">' + (toc_from(body) if toc else "")
    if not toc:
        layout_open = '<div class="wrap">'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SlotSense AI | Phase 2 {esc(doc_name)}</title>
{ICON}
<style>
{STYLE}{extra_css}
</style>
</head>
<body>
<a class="skip" href="#content">Skip to content</a>
<header class="doc-head">
  <div class="wrap">
    <div class="brand">{MARK}SlotSense AI <span class="doc">{esc(doc_name)}, Phase 2</span></div>
    <h1>{esc(h1)}</h1>
    <p class="lead">{lead}</p>
    <dl class="meta">
      <div><dt>Status</dt><dd>{esc(status)}</dd></div>
      <div><dt>Date</dt><dd>{DATE}</dd></div>
      <div><dt>Owner</dt><dd>{esc(owner)}</dd></div>
      <div><dt>Applies to</dt><dd>{esc(applies)}</dd></div>
    </dl>
    <nav class="doc-nav" aria-label="Phase 2 documents">
{nav}
    </nav>
  </div>
</header>
{layout_open}
  <main id="content">
{body}
  </main>
</div>
<footer class="doc-foot"><div class="wrap">
{footer_html}
</div></footer>
{(TOC_SCRIPT if toc else '') + script}
</body>
</html>
"""


def footer(sources: list[str], not_verified: list[str], note: str = "") -> str:
    def link(s: str) -> str:
        m = re.match(r"(.*?)(https?://\S+)\s*$", s)
        if m:
            label = m.group(1).strip(" :-") or m.group(2)
            return f'<a href="{esc(m.group(2))}">{inline(label)}</a>'
        return inline(s)

    parts = []
    if note:
        parts.append(f"<p>{note}</p>")
    if sources:
        parts.append("<p><b>Sources.</b></p><ul>" + "".join(f"<li>{link(s)}</li>" for s in sources) + "</ul>")
    if not_verified:
        parts.append("<p><b>Not verified in this version.</b></p><ul>" + "".join(f"<li>{inline(s)}</li>" for s in not_verified) + "</ul>")
    return "\n".join(parts)


def assemble(folders: list[Path]) -> tuple[str, list[str], list[str]]:
    body: list[str] = []
    sources: list[str] = []
    nv: list[str] = []
    import json

    for folder in folders:
        for part in sorted(folder.glob("part-*.html")):
            body.append(part.read_text(encoding="utf-8"))
        meta = folder / "meta.json"
        if meta.exists():
            m = json.loads(meta.read_text(encoding="utf-8"))
            sources += [s for s in m.get("sources", []) if s not in sources]
            nv += [s for s in m.get("not_verified", []) if s not in nv]
    return "\n".join(body), sources, nv
