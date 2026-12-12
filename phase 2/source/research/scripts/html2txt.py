import html
import re
import sys
from html.parser import HTMLParser


class Extract(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0
        self.in_main = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1
        if tag in ("tr", "p", "li", "h1", "h2", "h3", "h4", "br", "div", "table", "pre"):
            self.out.append("\n")
        if tag in ("td", "th"):
            self.out.append(" | ")
        cls = dict(attrs).get("class") or ""
        if "compare-yes" in cls:
            self.out.append("[Y]")
        elif "compare-no" in cls:
            self.out.append("[N]")
        elif "compare-" in cls:
            self.out.append("[" + cls + "]")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def main():
    src, dst = sys.argv[1], sys.argv[2]
    raw = open(src, encoding="utf-8", errors="replace").read()
    m = re.search(r"<article.*?</article>", raw, re.S)
    body = m.group(0) if m else raw
    p = Extract()
    p.feed(body)
    text = "".join(p.out)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    open(dst, "w", encoding="utf-8").write(html.unescape(text))


if __name__ == "__main__":
    main()
