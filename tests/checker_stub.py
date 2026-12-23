# SPDX-License-Identifier: MIT
"""Not a test: the part of `prose-check.py` the formatters read, for the tests that run one of them.

The checker ships in another repository, and `--checker` names the copy a caller pins. `fill-markdown.py` imports
`BACKTICK_SPAN`, and `format.sh` runs the file in these modes, each finding printed as a line and the text it names:

- `--print-width`: the column and the kind of a path. A page is read at 79 and any other file at 120; a path that is not
  there, and a page holding the checker's ignore-file marker, have a kind and no column.
- `--wrap`: a line left over that column, unless it is a page's line of two units, and with `--tie-list` a line that
  ends on a word of that list and has another line of text under it. The word `admits` stands for the prose checks this
  mode adds, which the formatter does not report. `--new` leaves out what the path held at a revision, and refuses
  a revision that is not one.
- `--config-header`: a line over 72.

An option beside a mode the checker does not take it with is a usage error, as it is there.
"""
import argparse
import os
import re
import subprocess
import sys
from collections import Counter

BACKTICK_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")


def text_at_revision(revision: str, path: str) -> str:
    """The text of `path` at `revision`, empty where that revision does not hold it; exits 2 for an invalid revision."""
    if subprocess.run(["git", "rev-parse", "--verify", "-q", revision + "^{commit}"], capture_output=True).returncode:
        sys.exit(2)
    return subprocess.run(["git", "show", f"{revision}:{path}"], capture_output=True, text=True).stdout


def wrap_findings(text: str, column: int, kind: str, ties):
    """Each finding in `text`, as its line number, its label with what it found, and the line."""
    lines = text.split("\n")
    for number, (line, next_line) in enumerate(zip(lines, lines[1:] + [""]), 1):
        if len(line) > column and (kind != "document" or len(BACKTICK_SPAN.sub("`", line).split()) > 2):
            yield number, f"{'comment' if kind == 'source' else kind}-width [{len(line)}>{column}]", line
        if next_line.strip() and line.split() and line.split()[-1] in ties:
            yield number, f"tie-ending [{line.split()[-1]}]", line
        if "admits" in line:
            yield number, "register-verb [admits]", line


def width_of(path: str, width):
    """The column of `path`, or `-` where it is not measured, and its kind."""
    if not os.path.exists(path):
        return "-", "missing"
    with open(path, encoding="utf-8") as handle:
        if "prose-check: ignore-file" in handle.read():
            return "-", "generated"
    return (width or 79, "document") if path.endswith(".md") else (width or 120, "source")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--print-width", action="store_true")
    parser.add_argument("--wrap", action="store_true")
    parser.add_argument("--config-header", action="store_true")
    parser.add_argument("--tie-list")
    parser.add_argument("--new")
    parser.add_argument("--width", type=int)
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()
    if args.tie_list and (not args.wrap or args.config_header or args.print_width):
        parser.error("--tie-list applies to --wrap")
    if args.new and (args.config_header or args.print_width):
        parser.error("--new does not apply to --config-header or --print-width")
    ties = []
    if args.tie_list:
        with open(args.tie_list, encoding="utf-8") as handle:
            ties = re.findall(r'"([a-z]+)"', handle.read().split("(defconst ai-tools-tie-words", 1)[1].split(")", 1)[0])
    finding_count = 0
    for path in args.paths:
        column, kind = (args.width or 72, "header") if args.config_header else width_of(path, args.width)
        if args.print_width:
            print(path, column, kind, sep="\t")
            continue
        if not args.wrap and not args.config_header:
            continue
        with open(path, encoding="utf-8") as handle:
            findings = wrap_findings(handle.read(), column, kind, ties)
        baseline_counts = Counter(finding[1:] for finding in wrap_findings(text_at_revision(args.new, path), column, kind, ties)
                        ) if args.new else Counter()
        for number, label, line in findings:
            if baseline_counts[label, line]:
                baseline_counts[label, line] -= 1
                continue
            finding_count += 1
            print(f"{path}:{number}: {label} -- reword the line\n    {line}")
    return 1 if finding_count else 0


if __name__ == "__main__":
    sys.exit(main())
