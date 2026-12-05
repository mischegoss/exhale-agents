#!/usr/bin/env python3
"""CI guard: fail the build if real-looking PII appears outside the synthetic fixtures.

Allowed: 555-01xx phone numbers (reserved for fiction), example.com/.org/.net emails, and
anything inside data/synthetic/ or evals/datasets/ (all invented).
"""

import re
import subprocess
import sys

ALLOWED_DIRS = ("data/synthetic/", "evals/datasets/")
SKIP_SUFFIXES = (".png", ".jpg", ".gif", ".pdf", ".ico")

PHONE = re.compile(r"\(?\b(\d{3})\)?[ .-]?(\d{3})[ .-](\d{4})\b")
EMAIL = re.compile(r"\b[\w.+-]+@([\w-]+(?:\.[\w-]+)+)\b")
SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
CARD = re.compile(r"\b(?:4\d{3}|5[1-5]\d{2}|3[47]\d{2})(?:[ -]?\d{4}){3}\b")

ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "anthropic.com", "users.noreply.github.com"}


def files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if not f.endswith(SKIP_SUFFIXES)]


def main() -> int:
    problems = []
    for f in files():
        if f.startswith(ALLOWED_DIRS) or f == "scripts/pii_scan.py":
            continue
        try:
            text = open(f, encoding="utf-8").read()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in PHONE.finditer(line):
                if not (m.group(2) == "555" and m.group(3).startswith("01")):
                    problems.append(f"{f}:{n}: phone-like number outside the 555-01xx fiction range")
            for m in EMAIL.finditer(line):
                if m.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                    problems.append(f"{f}:{n}: email with a non-example domain")
            if SSN.search(line) and "123-45-6789" not in line:
                problems.append(f"{f}:{n}: SSN-like number")
            if CARD.search(line):
                problems.append(f"{f}:{n}: card-like number")
    for p in problems:
        print(p)
    print(f"pii_scan: {len(problems)} problem(s) in tracked files")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
