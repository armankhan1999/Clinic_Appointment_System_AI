"""Print acceptance criteria of the given story IDs compactly: python show_ac.py E05-S05 E05-S09 ..."""
import sys
from scan_backlog import epics

want = set(sys.argv[1:])
for _, e in epics():
    for s in e.get("stories", []):
        if s["id"] in want:
            print(f"# {s['id']} {s['title']}")
            for i, ac in enumerate(s.get("acceptance", []), 1):
                print(f" {i}. G: {ac.get('given','')} W: {ac.get('when','')} T: {ac.get('then','')}")
            if s.get("notes"):
                print(f" notes: {s['notes']}")
