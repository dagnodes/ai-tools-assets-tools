#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Reflow the paragraphs of a Markdown page at a column, leaving every other block as written.

```bash
python3 formatters/fill-markdown.py --checker <prose-check.py> --width N [--lines A-B,C-D] [--] <file>...
```

The Markdown half of the formatter `formatters/format.sh` fronts, beside `formatters/fill-comments.sh` for a
source comment. It rewrites each file in place and prints one line per file. `--lines` names
1-based inclusive line ranges and confines the reflow to the blocks meeting one, which is how the
front door fills only what a diff touched. A file is read and written through `formatters/text_file.py`,
which refuses what is not plain text -- a symlink, a binary, a control or a bidi character -- and
the file is then reported, left as it is, and the run exits 1 after the others are filled.

Filled, with its structure kept: a paragraph under its own leading indent, a list item and its
continuation lines under a hanging indent the width of the marker, and a blockquote paragraph
under its `> ` prefix. Three rules decide where a break falls. One is shared with the comment
filler: a line does not end on a tie word, or on an auxiliary verb before its negation (the lists are
read from `formatters/emacs/ai-tools-fill.el`, their one home). Where a verb, its negation and the
unit after them do not fit on a line, the line ends on the verb. A tie word stays with the unit after
it over the column: the checker does not measure a page's line of two units, since no wrap shortens
it, where a quote mark or a list marker the line opens with is a unit as well. No line after the first
is one Markdown reads as another block, since a wrap that moves a fence, a pipe, a heading mark or a
list marker to a line start invents the block. The third is shared with the checker: no
break falls inside an inline code span (the span is the checker's `BACKTICK_SPAN`, read from the
`prose-check.py` that `--checker` names, its one home; the option has no default, since the checker
ships inside the `ai-tools-technical-writing` skill and a repository names the copy it pins), since a
span holds a literal -- a command line, an owner and mode, a flag with its operand -- that `grep`
finds only on one line; a span wider than the column runs the line over on its own, as the checker's
width rule expects.
A span also keeps the spaces and tabs it was written with; outside one, a run of them becomes one
space.

Left as written, because a line break inside is intentional: YAML frontmatter; a fenced block,
closed only by its own character at its own length or longer, so a nested fence holds; an HTML
comment from a `<!--` at a line start to its `-->`; an indented code block; a table row; an ATX
heading; a thematic break or setext underline; a link reference definition; an `<a>` anchor
line; a `[!NOTE]` alert line; a line ending in two spaces; and a line carrying
`prose-check: ignore`, which the checker skips as a line. The HTML set is the comment and the
anchor rather than CommonMark's block-tag table, because a token opening with `<` in this tree is
a placeholder (`<name>`, `<operator>`) that the full table reads as a tag and strands.

A column is counted in code points; every non-ASCII character this tree uses is one column wide.
"""
from __future__ import annotations

import argparse
import importlib.util
import pathlib
import re
import sys
from typing import Iterator, NamedTuple, Pattern

import text_file

TOOLS = pathlib.Path(__file__).resolve().parent
TIE_LIST = TOOLS / "emacs" / "ai-tools-fill.el"
IGNORE_MARKER = "prose-check: ignore"
CODE_INDENT = 4
RANGES = re.compile(r"^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$")

# The marker keeps the spaces it was written with: its width is the item's content indent.
ITEM = re.compile(r"^(\s*)([-*+] +|\d+[.)] +)(\S.*)$")
FENCE_MARK = re.compile(r"^\s*(`{3,}|~{3,})")
COMMENT_OPEN, COMMENT_CLOSE = re.compile(r"^\s*<!--"), "-->"
FRONTMATTER = re.compile(r"^---\s*$")
QUOTE = re.compile(r"^(\s*(?:>\s?)+)(.*)$")
ALERT = re.compile(r"^\[![A-Z]+\]\s*$")
HARD_BREAK = re.compile(r"\S {2,}$")
# A line that is its own block: copied through, and it ends the run before it.
BLOCK = re.compile(r"^\s*(?:\||#{1,6} |(?:[-*_][ \t]*){3,}$|=+\s*$|\[[^\]]+\]:|<(?:!|\?|/?a\b))")
# A token that opens a block when it is first on a line.
LINE_START_BLOCK = re.compile(
    r"^(?:`{3,}|~{3,}|\||#{1,6}$|#{1,6}\W|[-*+]$|[-*_]{3,}$|=+$|\d+[.)]$|>|<!--|<a\b|</a>)")

# Alone on a line under a line of text, a heading's underline. A dash in prose otherwise, so a line may begin with it.
UNDERLINE = "--"

# What surrounds a word without being part of it: emphasis, quotation marks and parentheses. A backtick marks a literal,
# so it is not one of them. The comment filler states the same sets as `ai-tools-fill--word-opens' and its neighbours.
WORD_OPENS = "(\"'“‘*_"
WORD_CLOSES = "\"'”’*_"
CONTRACTION = re.compile(r"[a-z]+n['’]t")


class Rules(NamedTuple):
    """The rules read from their homes at start: the comment filler's word lists and the checker's
    code-span pattern."""

    ties: frozenset[str]
    auxiliaries: frozenset[str]
    auxiliaries_before_not: frozenset[str]
    negations: frozenset[str]
    span: Pattern[str]


def word_list(name: str, min_words: int) -> frozenset[str]:
    """The words of the comment filler's constant `name`; exits where it holds fewer than `min_words`."""
    try:
        text = TIE_LIST.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        sys.exit(f"fill-markdown: cannot read the tie list: {exc}")
    match = re.search(rf"\(defconst {name}\s*'\(((?:\s*\"[a-z]+\")+)\s*\)", text)
    words = frozenset(re.findall(r'"([a-z]+)"', match.group(1))) if match else frozenset()
    if len(words) < min_words:
        sys.exit(f"fill-markdown: no {name} list in {TIE_LIST}")
    return words


def read_rules(checker_path: pathlib.Path) -> Rules:
    """The rules a fill applies, the code-span pattern from the checker at `checker_path`."""
    return Rules(ties=word_list("ai-tools-tie-words", 10), auxiliaries=word_list("ai-tools-auxiliary-verbs", 10),
                 auxiliaries_before_not=word_list("ai-tools-auxiliary-verbs-before-not", 1),
                 negations=word_list("ai-tools-negations", 3), span=code_span_pattern(checker_path))


def code_span_pattern(checker_path: pathlib.Path) -> Pattern[str]:
    """The checker's `BACKTICK_SPAN`, the one statement of what a code span is; exits when absent."""
    try:
        spec = importlib.util.spec_from_file_location("prose_check", checker_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"no module at {checker_path}")
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        return checker.BACKTICK_SPAN
    except (OSError, AttributeError, ImportError, SyntaxError) as exc:
        sys.exit(f"fill-markdown: cannot read the code-span rule from {checker_path}: {exc}")


def units(text: str, span: Pattern[str]) -> list[str]:
    """`text`'s whitespace-separated words, with the words of one code span joined into a unit.

    A break falls only between units, so a span stays on one line. A unit keeps the whitespace
    `text` holds inside the span, since a span is a literal: `wrap()` puts one space between units
    and does not read inside one.
    """
    spans = [(match.start(), match.end()) for match in span.finditer(text)]
    out: list[str] = []
    previous = None
    for word in re.finditer(r"\S+", text):
        inside = previous is not None and any(
            start < word.start() and end > previous for start, end in spans)
        if inside:
            out[-1] += text[previous:word.end()]
        else:
            out.append(word.group(0))
        previous = word.end()
    return out


def is_tie(word: str, ties: frozenset[str]) -> bool:
    """Whether a line may not end on `word`: a tie word or a contraction in `n't`. A mark that closes a
    sentence stays on the word and keeps it out (the comment filler's rule)."""
    bare = word.lstrip(WORD_OPENS).rstrip(WORD_CLOSES + ",;:)`").lower()
    return bare in ties or bool(CONTRACTION.fullmatch(bare))


def is_auxiliary_pair(word: str, following: str, rules: Rules) -> bool:
    """Whether `word` is an auxiliary verb and `following` the negation that completes it. A comma or a
    closing parenthesis after the verb ends its phrase, and a word with a backtick is a literal (the
    comment filler's rule)."""
    verb = word.lstrip(WORD_OPENS).rstrip(WORD_CLOSES).lower()
    negation = following.lstrip(WORD_OPENS).rstrip(WORD_CLOSES + ".,;:!?)").lower()
    return (verb in rules.auxiliaries and negation in rules.negations
            or verb in rules.auxiliaries_before_not and negation == "not")


def opens_block(line: str) -> bool:
    """Whether `line`, under a line of its paragraph, would be read as a block of its own, as `runs()`
    reads it back or as an `UNDERLINE` alone. `LINE_START_BLOCK` names the words that open one whatever
    follows them."""
    return line == UNDERLINE or boundary(line)


def reading(first: str, text: str) -> list[bool]:
    """What the line that opens a paragraph is read as: each block `text` is, with and without the prefix
    `first` before it. A fill that changes it makes the opening of the paragraph another block."""
    blocks = (BLOCK, ITEM, FENCE_MARK, COMMENT_OPEN, QUOTE, ALERT)
    return [bool(block.match(line)) for line in (text, first + text) for block in blocks]


def wrap(words: list[str], opening: str, first: str, cont: str, width: int, rules: Rules) -> list[str] | None:
    """`words` (the units of `units()`) as lines at `width`, under the prefix `first` then `cont`. None where no way to
    break them keeps what the paragraph is read as, `opening` being its first line as written.

    Of every way to break the paragraph, this is the one with the fewest columns past `width`, then the
    fewest auxiliary verbs parted from their negation, then the longest first line, and so on down. No
    line ends on a tie word, none after the first opens a block, and the first is read as `opening` is.
    The comment filler chooses by the same order in `ai-tools-fill--line-ends`.
    """
    count = len(words)
    held = [is_tie(word, rules.ties) for word in words]
    parts = [is_auxiliary_pair(*pair, rules) for pair in zip(words, words[1:])]
    opened_as = reading(first, opening)

    def is_allowed(start: int, stop: int) -> bool:
        line = " ".join(words[start:stop])
        return not opens_block(line) if start else reading(first, line) == opened_as

    # For the text from each unit on, the best way to break it: its columns past `width`, the verbs it parts,
    # and the unit its second line starts with. A line that begins with a letter does not open a block.
    best: list[tuple[float, int, int]] = [(0, 0, count)] * (count + 1)
    for start in range(count - 1, -1, -1):
        chosen: tuple[float, int, int] = (float("inf"), 0, count)
        if start and LINE_START_BLOCK.match(words[start]):  # no line may start here, whatever follows
            best[start] = chosen
            continue
        columns = len(cont if start else first) - 1
        for stop in range(start + 1, count + 1):
            columns += 1 + len(words[stop - 1])
            excess = max(0, columns - width)
            if excess > chosen[0]:
                break
            if stop < count and held[stop - 1]:
                continue
            cost = (excess + best[stop][0], best[stop][1] + (stop < count and parts[stop - 1]))
            if cost <= chosen[:2] and (words[start][0].isalpha() or is_allowed(start, stop)):
                chosen = (*cost, stop)
        best[start] = chosen
    if best[0][0] == float("inf"):
        return None
    lines, start = [], 0
    while start < count:
        stop = best[start][2]
        lines.append((cont if start else first) + " ".join(words[start:stop]))
        start = stop
    return lines


def boundary(line: str) -> bool:
    """Whether `line` stands outside a paragraph run: blank, or a block of its own."""
    return (not line.strip() or bool(ITEM.match(line)) or bool(BLOCK.match(line))
            or bool(FENCE_MARK.match(line)) or bool(COMMENT_OPEN.match(line))
            or bool(QUOTE.match(line)) or IGNORE_MARKER in line or bool(HARD_BREAK.search(line))
            or bool(ALERT.match(line.strip())))


def run_end(source: list[str], start: int) -> int:
    """The index after the run of paragraph lines beginning at `start`."""
    index = start
    while index < len(source) and not boundary(source[index]):
        index += 1
    return index


def quote_end(source: list[str], start: int, prefix: str) -> int:
    """The index after the run of blockquote lines at `start` sharing `prefix`."""
    index = start
    while index < len(source):
        match = QUOTE.match(source[index])
        if not match or match.group(1) != prefix or boundary(match.group(2)):
            break
        index += 1
    return index


def touches(start: int, end: int, ranges: list[tuple[int, int]] | None) -> bool:
    """Whether the source lines [start, end) meet a `--lines` range; every run does with none."""
    return ranges is None or any(low <= end and high >= start + 1 for low, high in ranges)


def runs(source: list[str]) -> Iterator[tuple[int, int, str, str, list[str]]]:
    """Yield (start, end, first, cont, text) for each run of paragraph lines in `source`, in
    order: its line range, the prefix of its first line and of a continuation line, and its
    lines with those prefixes removed. A line outside every run is a block of its own, left as
    written; the frontmatter, a fenced block and an HTML comment are skipped whole.
    """
    index = 0
    fence, fence_prefix = None, ""
    # Four spaces open an indented code block outside a list; inside one they are a continuation paragraph under a wide
    # marker. `listed` holds from a list item to the next line at the margin, the rule `prose-check.py` reads a document
    # with.
    listed = False
    if source and FRONTMATTER.match(source[0]):
        index = 1
        while index < len(source):
            index += 1
            if FRONTMATTER.match(source[index - 1]):
                break
    while index < len(source):
        line = source[index]
        quoted = QUOTE.match(line)
        body = line[len(fence_prefix):] if fence is not None and line.startswith(fence_prefix) else line
        mark = FENCE_MARK.match(body)
        indent_width = len(line) - len(line.lstrip(" "))
        if fence is None and not mark:  # a fence and its content leave the state alone
            if ITEM.match(line):
                listed = True
            elif line.strip() and indent_width < 2:
                listed = False
        if fence is not None:
            if mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence):
                fence = None
            index += 1
        elif FENCE_MARK.match(line) or (quoted and FENCE_MARK.match(quoted.group(2))):
            fence_prefix = quoted.group(1) if quoted else ""
            fence = FENCE_MARK.match(line[len(fence_prefix):]).group(1)
            index += 1
        elif COMMENT_OPEN.match(line):
            while index < len(source):
                index += 1
                if COMMENT_CLOSE in source[index - 1]:
                    break
        elif quoted:
            prefix, rest = quoted.groups()
            if boundary(rest):
                index += 1
            else:
                end = quote_end(source, index + 1, prefix)
                yield index, end, prefix, prefix, [QUOTE.match(l).group(2) for l in source[index:end]]
                index = end
        elif ITEM.match(line) and IGNORE_MARKER not in line and not HARD_BREAK.search(line):
            indent, marker, rest = ITEM.match(line).groups()
            end = run_end(source, index + 1)
            yield index, end, indent + marker, indent + " " * len(marker), [rest, *source[index + 1:end]]
            index = end
        elif boundary(line) or (indent_width >= CODE_INDENT and not listed):
            index += 1  # blank, a block of its own, or an indented code block
        else:
            indent = line[:indent_width]
            end = run_end(source, index + 1)
            yield index, end, indent, indent, source[index:end]
            index = end


def join_run_lines(lines: list[str]) -> str:
    """A run's lines as one line of text, with one space where each line ended.

    The whitespace at a line's ends is dropped: its indent, which Markdown drops as well, and what
    stands before the line end, so a code span split over two lines comes out holding one space at
    the split.
    """
    return " ".join(line.strip(" \t") for line in lines)


def reflow(source: list[str], width: int, rules: Rules,
           ranges: list[tuple[int, int]] | None = None) -> tuple[list[str], int]:
    """`source` (a list of lines) reflowed at `width`; returns (lines, blocks filled)."""
    out: list[str] = []
    index, filled = 0, 0
    for start, end, first, cont, text in runs(source):
        out.extend(source[index:start])
        joined = join_run_lines(text)
        lines = None
        # No line of a run holds an `IGNORE_MARKER`, so one in the joined text stands across a line end. Joined, it
        # would take its line out of the paragraph.
        if touches(start, end, ranges) and IGNORE_MARKER not in joined:
            lines = wrap(units(joined, rules.span), text[0].strip(" \t"), first, cont, width, rules)
        out.extend(source[start:end] if lines is None else lines)
        filled += lines is not None
        index = end
    out.extend(source[index:])
    return out, filled


def parse_ranges(text: str) -> list[tuple[int, int]]:
    """`A-B,C-D` as a list of (A, B) pairs, 1-based and inclusive; `A` alone is one line.

    Raises `ValueError` for anything else: a range out of order, a line 0, a token that is not a
    number.
    """
    if not RANGES.match(text):
        raise ValueError(f"not a range list: {text!r}")
    ranges = []
    for part in text.split(","):
        low, _, high = part.partition("-")
        pair = (int(low), int(high or low))
        if pair[0] < 1 or pair[1] < pair[0]:
            raise ValueError(f"not a range: {part!r}")
        ranges.append(pair)
    return ranges


def positive_int(text: str) -> int:
    """`text` as an int of one or more, for argparse."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not a column")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="reflow Markdown paragraphs at a column")
    parser.add_argument("--checker", type=pathlib.Path, required=True, metavar="PROSE_CHECK",
                        help="the prose-check.py whose code-span rule the filler reads; no default")
    parser.add_argument("--width", type=positive_int, required=True, help="the column to wrap at")
    parser.add_argument("--lines", metavar="RANGES",
                        help="fill only the blocks meeting these 1-based line ranges, `A-B,C-D`")
    parser.add_argument("paths", nargs="+", metavar="FILE")
    args = parser.parse_args(argv)
    try:
        ranges = parse_ranges(args.lines) if args.lines else None
    except ValueError as exc:
        parser.error(f"--lines: {exc}")
    rules = read_rules(args.checker)
    status = 0
    for path in args.paths:
        try:
            text, seen = text_file.read(path)
            lines, filled = reflow(text.split("\n"), args.width, rules, ranges)
            joined = "\n".join(lines)
            if joined != text:
                text_file.write(path, joined, seen)
        except text_file.Refused as exc:
            print(f"fill-markdown: {exc}", file=sys.stderr)
            status = 1
            continue
        except OSError as exc:
            print(f"fill-markdown: cannot read {path}: {exc.strerror}", file=sys.stderr)
            status = 1
            continue
        print(f"{path}: {filled} block(s) filled at {args.width} columns")
    return status


if __name__ == "__main__":
    sys.exit(main())
