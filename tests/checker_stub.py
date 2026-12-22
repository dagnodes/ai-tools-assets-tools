# SPDX-License-Identifier: MIT
"""Not a test: the part of `prose-check.py` the formatters read, for the tests that run one of them.

The checker ships in another repository, and `--checker` names the copy a caller pins. `fill-markdown.py` imports
`BACKTICK_SPAN`; `format.sh` runs the file, for the column and the kind of a path (`--print-width`) and for the lines
left over that column (`--wrap`), a line and the text it names per finding. A page is read at 79 and any other file
at 120; a path that is not there, and a page holding the checker's ignore-file marker, have a kind and no column.
"""
import argparse
import os
import re
import sys

BACKTICK_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")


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
    parser.add_argument("--width", type=int)
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()
    finding_count = 0
    for path in args.paths:
        column, kind = width_of(path, args.width)
        if args.print_width:
            print(path, column, kind, sep="\t")
            continue
        with open(path, encoding="utf-8") as handle:
            for number, line in enumerate(handle.read().split("\n"), 1):
                if len(line) > column:
                    finding_count += 1
                    label = "document-width" if kind == "document" else "comment-width"
                    print(f"{path}:{number}: {label} [{len(line)}>{column}] -- wrap the line\n    {line}")
    return 1 if finding_count else 0


if __name__ == "__main__":
    sys.exit(main())
