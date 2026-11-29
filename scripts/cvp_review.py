#!/usr/bin/env python3
"""Security review of changed or tracked source files, run inside GitHub Actions.

Authenticates through Workload Identity Federation - the Anthropic client picks
up the federation environment variables with no API key present.

    python3 scripts/cvp_review.py --out "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from anthropic import Anthropic

MODEL = os.environ.get("REVIEW_MODEL", "claude-opus-5-5")
MAX_TOKENS = 4000
MAX_FILES = 40
MAX_FILE_CHARS = 60_000

SOURCE_SUFFIXES = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".swift", ".go", ".rs",
    ".rb", ".php", ".java", ".kt", ".c", ".h", ".cpp", ".cs", ".sh", ".bash", ".sql",
}

EXCLUDE_PARTS = {"node_modules", "vendor", "third-party", "dist", "build", ".claude"}

PROMPT = """Review this file for security defects.

File: {path}

Report only defects you can point at in this file. For each: the line or
function, what an attacker does with it, and the fix.

Look for injection (SQL, command, template, XSS), authentication and session
handling, authorization gaps, secrets in source, unsafe deserialization, path
traversal, SSRF, weak crypto or randomness, security-relevant race conditions,
and missing validation at trust boundaries.

Skip style, naming, and performance. If there are no security defects, reply
with exactly: NO FINDINGS

```
{content}
```"""


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def target_files() -> list[Path]:
    """Changed files on a pull request, otherwise everything tracked."""
    base = os.environ.get("BASE_REF", "")
    listing = git("diff", "--name-only", base, "HEAD") if base else git("ls-files")

    files: list[Path] = []
    for rel in listing.splitlines():
        path = Path(rel)
        if path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        if any(part in EXCLUDE_PARTS for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return files[:MAX_FILES]


def review(client: Anthropic, path: Path) -> str | None:
    try:
        content = path.read_text(encoding="utf-8")[:MAX_FILE_CHARS]
    except (UnicodeDecodeError, OSError):
        return None

    message = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": PROMPT.format(path=path, content=content)}],
    )
    body = "".join(b.text for b in message.content if b.type == "text").strip()
    return None if body == "NO FINDINGS" or not body else body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="also append the report here")
    args = parser.parse_args()

    if os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is set; it overrides federation. Unset it.", file=sys.stderr)
        return 2

    files = target_files()
    if not files:
        print("No source files to review.")
        return 0

    print(f"Reviewing {len(files)} file(s) with {MODEL}", file=sys.stderr)
    client = Anthropic()

    sections: list[str] = []
    for path in files:
        finding = review(client, path)
        if finding:
            sections.append(f"### `{path}`\n\n{finding}")
            print(f"  findings: {path}", file=sys.stderr)
        else:
            print(f"  clean:    {path}", file=sys.stderr)

    if not sections:
        report = f"## Security review\n\nNo findings across {len(files)} file(s).\n"
        Path("findings.md").unlink(missing_ok=True)
    else:
        report = (f"## Security review\n\n{len(sections)} of {len(files)} file(s) "
                  f"have findings.\n\n" + "\n\n---\n\n".join(sections) + "\n")
        Path("findings.md").write_text(report)

    print(report)
    if args.out:
        with args.out.open("a") as fh:
            fh.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
