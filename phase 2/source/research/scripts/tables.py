import re
import sys
from html.parser import HTMLParser


class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.stack = []
        self.cell = None
        self.row = None
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "table":
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        cls = dict(attrs).get("class") or ""
        if self.cell is not None:
            if "compare-yes" in cls:
                self.cell.append("Y")
            elif "compare-no" in cls:
                self.cell.append("N")
            elif "compare-" in cls:
                self.cell.append(cls)
            if tag == "br":
                self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None and self.stack:
            self.stack[-1].append(self.row)
            self.row = None
        elif tag == "table" and self.stack:
            self.tables.append(self.stack.pop())

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)


def main():
    raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    pattern = re.compile(sys.argv[2], re.I) if len(sys.argv) > 2 else None
    p = Tables()
    p.feed(raw)
    for ti, t in enumerate(p.tables):
        header = t[0] if t else []
        for r in t:
            line = " | ".join(r)
            if r is header or pattern is None or pattern.search(line):
                print(f"T{ti}: {line}")


if __name__ == "__main__":
    main()
