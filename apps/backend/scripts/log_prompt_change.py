"""Add a new prompt or routing version to the change log (P6-S05-AC1).

    uv run python scripts/log_prompt_change.py booking 2 --author NAME --eval-run RUN_ID --summary TEXT

Run it after the evaluation suite has passed on the new file. It works out the hashes, refuses a version that
is already logged or is not the next one, and appends the entry to assistant/prompts/changes.toml.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from clinic.assistant.prompts.registry import CHANGE_LOG, FILES, Change, PromptError, hashes, read_change_log
from clinic.assistant.wiring import chat_registry


def new_entry(args: argparse.Namespace, root: Path) -> Change:
    last = max((c.version for c in read_change_log(root) if c.key == args.key), default=0)
    if args.version != last + 1:
        raise PromptError(f"the next version of {args.key} to log is {last + 1}, not {args.version}")
    file_sha256, content_sha256 = hashes(args.key, args.version, chat_registry().specs, root)
    return Change(
        key=args.key,
        version=args.version,
        file_sha256=file_sha256,
        content_sha256=content_sha256,
        author=args.author,
        date=datetime.now(UTC).date(),
        eval_run=args.eval_run,
        summary=args.summary,
    )


def main(argv: Sequence[str] | None = None, *, files: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add a prompt version to the change log.")
    parser.add_argument("key")
    parser.add_argument("version", type=int)
    parser.add_argument("--author", required=True)
    parser.add_argument("--eval-run", required=True, help="id of the run that passed, or 'pending'")
    parser.add_argument("--summary", required=True)
    args = parser.parse_args(argv)
    root = files or Path(str(FILES))
    try:
        change = new_entry(args, root)
    except (PromptError, ValidationError) as exc:
        print(exc, file=sys.stderr)
        return 1
    # A JSON string or number is also a TOML one; a date is written bare.
    lines = [
        f"{name} = {value.isoformat() if name == 'date' else json.dumps(value, ensure_ascii=False)}\n"
        for name, value in change
    ]
    with (root / CHANGE_LOG).open("a", encoding="utf-8", newline="\n") as log:
        log.write("\n[[change]]\n" + "".join(lines))
    print(f"logged {args.key} v{args.version:03d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
