# SPDX-License-Identifier: MIT
"""Drives the formatters: the reflow gate over a scratch repository, a page and a shell file in turn, the table
aligner's block boundaries over strings and files, the Markdown filler over the code spans of a page, and, where Emacs
is installed, the comment filler over one shape per file.

`formatters/verify-reflow.py` is run as a command, since its exit status is what a reflow commit is gated on;
`formatters/align-tables.py` is imported for `realign()` and run once as a command; `formatters/fill-comments.sh` is run
as a command over each file. A formatter that reads the checker is given `checker_stub.py`.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = pathlib.Path(__file__).resolve().parent
REPOSITORY = TESTS.parent
FORMATTERS = REPOSITORY / "formatters"
CHECKER_STUB = TESTS / "checker_stub.py"
sys.path.insert(0, str(FORMATTERS))


def load(script: str):
    """Import a formatter whose file name carries a hyphen, as a module."""
    name = script.replace("-", "_").removesuffix(".py")
    loader = importlib.machinery.SourceFileLoader(name, str(FORMATTERS / script))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def run(script: str, *arguments: str):
    completed = subprocess.run([sys.executable, str(FORMATTERS / script), *arguments], capture_output=True, text=True)
    return completed.returncode, completed.stdout, completed.stderr


class VerifyReflow(unittest.TestCase):
    """One page committed, then reflowed in the tree."""

    ORIGINAL = "# Page\n\nOne two three four\nfive six.\n"
    REFLOWED = "# Page\n\nOne two\nthree four five\nsix.\n"

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Ada Example")
        self.git("config", "user.email", "ada@example.org")
        (self.repo / "page.md").write_text(self.ORIGINAL, encoding="utf-8")
        self.git("add", "page.md")
        self.git("commit", "-q", "-m", "base")
        (self.repo / "page.md").write_text(self.REFLOWED, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.repo)

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True).stdout

    def verify(self, *arguments: str):
        return run("verify-reflow.py", "--repo", str(self.repo), *arguments)

    def test_a_pure_reflow_passes_and_a_changed_word_fails(self):
        status, stdout, stderr = self.verify("--base", "HEAD", "--", "page.md")
        self.assertEqual((status, stderr), (0, ""))
        self.assertIn("1 pure reflow(s), 0 failure(s), 0 skipped", stdout)
        (self.repo / "page.md").write_text(self.REFLOWED.replace("five", "FIVE"), encoding="utf-8")
        status, stdout, _ = self.verify("--base", "HEAD", "--", "page.md")
        self.assertEqual(status, 1)
        self.assertIn("FAIL page.md: token differs", stdout)

    def test_a_base_that_does_not_exist_is_an_error_not_a_run_of_skipped_paths(self):
        plain = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, plain)
        for arguments in (["--repo", str(self.repo), "--base", "no-such-revision"],
                          ["--repo", str(self.repo), "--against", str(self.repo / "no-such-directory")],
                          ["--repo", str(plain), "--base", "HEAD"]):
            status, stdout, stderr = run("verify-reflow.py", *arguments, "--", "page.md")
            self.assertEqual(status, 1, arguments)
            self.assertIn("verify-reflow: ", stderr, arguments)
            self.assertNotIn("SKIP", stdout, arguments)

    def test_a_path_the_base_does_not_hold_is_skipped_and_one_the_tree_does_not_hold_fails(self):
        (self.repo / "new.md").write_text("# New\n", encoding="utf-8")
        status, stdout, _ = self.verify("--base", "HEAD", "--", "page.md", "new.md")
        self.assertEqual(status, 0)
        self.assertIn("SKIP new.md: the base does not hold new.md", stdout)
        self.assertIn("1 pure reflow(s), 0 failure(s), 1 skipped", stdout)
        status, stdout, _ = self.verify("--base", "HEAD", "--", "missing.md")
        self.assertEqual(status, 1)
        self.assertIn("FAIL missing.md: unreadable, ", stdout)

    def test_against_reads_the_base_copies_under_a_directory(self):
        base = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        (base / "page.md").write_text(self.ORIGINAL, encoding="utf-8")
        status, stdout, stderr = self.verify("--against", str(base), "--", "page.md")
        self.assertEqual((status, stderr), (0, ""))
        self.assertIn("1 pure reflow(s)", stdout)


class VerifyReflowSource(unittest.TestCase):
    """A shell file committed, then rewritten in the tree: the comparisons only a source file's comments carry, and
    the report every comparison makes."""

    TABLE = ("# The outputs:\n"
             "#   alpha  one\n"
             "#   gamma  two\n"
             "#          more of two\n"
             "x=1\n")

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        for arguments in (["init", "-q", "-b", "main"], ["config", "user.name", "Ada Example"],
                          ["config", "user.email", "ada@example.org"]):
            subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True)

    def commit(self, name: str, text: str) -> None:
        (self.repo / name).write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", name], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", name], check=True, capture_output=True)

    def verify(self, name: str, tree: str):
        (self.repo / name).write_text(tree, encoding="utf-8")
        return run("verify-reflow.py", "--repo", str(self.repo), "--base", "HEAD", "--", name)

    def test_a_table_realigned_at_another_column_passes(self):
        self.commit("table.sh", self.TABLE)
        status, stdout, _ = self.verify("table.sh", self.TABLE.replace("  one", "    one").replace("  two", "    two")
                                        .replace("#          more", "#            more"))
        self.assertEqual(status, 0, stdout)

    def test_a_continuation_that_left_its_column_fails(self):
        self.commit("table.sh", self.TABLE)
        status, stdout, _ = self.verify("table.sh", self.TABLE.replace("#          more", "#         more"))
        self.assertEqual(status, 1, stdout)
        self.assertIn("FAIL table.sh: column alignment differs at base line 2, tree line 2", stdout)

    def test_rows_that_no_longer_align_fail(self):
        self.commit("table.sh", self.TABLE)
        status, stdout, _ = self.verify("table.sh", self.TABLE.replace("  one", "    one"))
        self.assertEqual(status, 1, stdout)
        self.assertIn("column alignment differs", stdout)

    def test_a_row_a_fill_joined_fails(self):
        self.commit("table.sh", self.TABLE)
        status, stdout, _ = self.verify("table.sh", self.TABLE.replace("#   gamma  two", "#   gamma two"))
        self.assertEqual(status, 1, stdout)
        self.assertIn("column table differs", stdout)

    def test_every_difference_is_reported_and_a_respaced_line_apart(self):
        page = ("# Page\n\nOne two three.\n\n```bash\nsudo ai-tools  status\n```\n\nFour five six.\n")
        self.commit("page.md", page)
        status, stdout, _ = self.verify("page.md", page.replace("One", "ONE").replace("six", "SIX")
                                        .replace("tools  status", "tools status"))
        self.assertEqual(status, 1, stdout)
        self.assertIn("FAIL page.md: respaced line differs at base line 6, tree line 6", stdout)
        self.assertIn("FAIL page.md: token differs at base line 3, tree line 3", stdout)
        self.assertIn("FAIL page.md: token differs at base line 9, tree line 9", stdout)


@unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
class FillComments(unittest.TestCase):
    """`formatters/fill-comments.sh` at 72 columns over one shape per file: the shapes it fills by rules of their own,
    and the shapes it must leave as written beside them. Each fill is run a second time, which must leave the file as
    the first left it."""

    CASES = {
        "hanging paragraph": (
            "# conf_warn [code] <message...> : this library's one report, on stderr. A leading code goes\n"
            "#   on its own line ahead of the message,\n"
            "#   the shape the harness reads.\n"
            "conf_warn() { :; }\n"
            "\n"
            "# Usage:\n"
            "#   bash tools/format.sh\n"
            "#   bash tools/lib/assets.sh fetch\n",
            "# conf_warn [code] <message...> : this library's one report, on stderr.\n"
            "#   A leading code goes on its own line ahead of the message, the shape\n"
            "#   the harness reads.\n"
            "conf_warn() { :; }\n"
            "\n"
            "# Usage:\n"
            "#   bash tools/format.sh\n"
            "#   bash tools/lib/assets.sh fetch\n"),
        "two-column block": (
            "# The ordering is read through one of two entry points.\n"
            "# read_user <user>  -- read that account's ordering, as root\n"
            "# read_here         -- read this process's own ordering\n"
            "\n"
            "# The entry points, one per account:\n"
            "# alpha -- read the first account\n"
            "# gamma -- read the second account\n",
            None),
        "dashes a wrap put at one column": (
            "# The tool reads the key every release has used\n"
            "# text -- input, patch, and command, which is what codex sends through code\n"
            "# mode -- so a rename degrades to no path rather than to a parse failure. And then some more words.\n",
            "# The tool reads the key every release has used text -- input, patch,\n"
            "# and command, which is what codex sends through code mode --\n"
            "# so a rename degrades to no path rather than to a parse failure.\n"
            "# And then some more words.\n"),
        "table continuation": (
            "# The inputs:\n"
            "#   selinux-mode     getenforce output (\"Enforcing\" when type enforcement is active)\n"
            "#   module-present   \"yes\" when the module is live\n"
            "x=1\n",
            "# The inputs:\n"
            "#   selinux-mode     getenforce output (\"Enforcing\" when type\n"
            "#                    enforcement is active)\n"
            "#   module-present   \"yes\" when the module is live\n"
            "x=1\n"),
        "decorated header": (
            "f() {\n"
            "    # ── Scope: which files, and which of their lines grew ─────────────────\n"
            "    # " + "─" * 76 + "\n"
            "    :\n"
            "}\n",
            "f() {\n"
            "    # ── Scope: which files, and which of their lines grew ─────────────\n"
            "    # " + "─" * 76 + "\n"
            "    :\n"
            "}\n"),
        "renamed first column": (
            "# The plan's outputs:\n"
            "#   mode            getenforce output\n"
            "#   module-present-and-loaded  the module is live, as the probe\n"
            "#                   classifies it\n"
            "#   label           the entrypoint's live label\n"
            "x=1\n",
            "# The plan's outputs:\n"
            "#   mode                       getenforce output\n"
            "#   module-present-and-loaded  the module is live, as the probe\n"
            "#                              classifies it\n"
            "#   label                      the entrypoint's live label\n"
            "x=1\n"),
        "rule characters inside a code span": (
            "# The hook reads the patch text, and a value that is not patch text does not match the `*** ... File:` "
            "line.\n"
            "x=1\n"
            "# ── A banner that stays ──────\n"
            "# A paragraph after the banner.\n",
            "# The hook reads the patch text, and a value that is not patch text does\n"
            "# not match the `*** ... File:` line.\n"
            "x=1\n"
            "# ── A banner that stays ──────\n"
            "# A paragraph after the banner.\n"),
        "table of three columns": (
            "# The verdicts:\n"
            "#   explicit \"Enforcing\" / \"1\"            = confirmed         -> allow\n"
            "#   \"unknown\" alone, or \"Permissive\"/\"0\" = not confirmed     -> warn\n"
            "# The registry:\n"
            "#   scope    = system       -- checkable unprivileged\n"
            "#              sandbox-user  -- a unit in the sandbox account\n"
            "#   severity = critical      -- down affects a session\n"
            "#   stamp     = a last-run stamp, or empty\n"
            "x=1\n",
            None),
    }

    # A contract line the filler keeps for its two-space gap opens a span the next line closes, and a later span
    # follows. Filled on its own, the second line reads the prose between the two spans as a span and leaves it on one
    # line.
    SPLIT_SPAN = ("# print_run <verb>  -- print the command `tool run <verb>\n"
                  "# [<option>...]`, which a reader pastes as one line, and which takes a `name` where the run was "
                  "given one.\n"
                  "print_run() { :; }\n")
    NEIGHBOUR = "# A paragraph beside it runs past the column this fill is given, so the fill wraps it.\n"
    NEIGHBOUR_FILLED = "# A paragraph beside it runs past the column this fill is given,\n# so the fill wraps it.\n"

    def fill(self, path: pathlib.Path, *options: str) -> str:
        """Fill `path` at 72 columns and return what the run reported."""
        completed = subprocess.run(["bash", str(FORMATTERS / "fill-comments.sh"), "--width", "72", *options, "--",
                                    str(path)], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stderr

    def scratch_file(self, text: str) -> pathlib.Path:
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        path = scratch / "case.sh"
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_paragraph_a_code_span_crosses_into_is_left_and_reported(self):
        path = self.scratch_file(self.SPLIT_SPAN + "\n" + self.NEIGHBOUR)
        report = self.fill(path)
        self.assertEqual(path.read_text(encoding="utf-8"), self.SPLIT_SPAN + "\n" + self.NEIGHBOUR_FILLED)
        self.assertIn(f"fill-comments: {path}:1: a code span opens here and closes on line 2", report)

        path = self.scratch_file(self.SPLIT_SPAN + "\n" + self.NEIGHBOUR)
        report = self.fill(path, "--lines", "2-2")
        self.assertEqual(path.read_text(encoding="utf-8"), self.SPLIT_SPAN + "\n" + self.NEIGHBOUR)
        self.assertIn(f"{path}:1: a code span opens here and closes on line 2", report)

        report = self.fill(path, "--lines", "5-5")
        self.assertEqual(path.read_text(encoding="utf-8"), self.SPLIT_SPAN + "\n" + self.NEIGHBOUR_FILLED)
        self.assertNotIn("a code span opens here", report, "a paragraph outside the range was reported")

    def test_a_span_is_followed_over_every_kept_line_between(self):
        """A line of one option, which the filler keeps, stands between the line the span opens on and the paragraph."""
        crossing = ("# print_run <verb>  -- print the command `tool run <verb>\n"
                    "# --verbose\n"
                    "# --name x`, which a reader pastes as one line, and which takes a `name` where the run was given "
                    "one.\n")
        path = self.scratch_file(crossing)
        self.assertIn(f"{path}:1: a code span opens here and closes on line 3", self.fill(path))
        self.assertEqual(path.read_text(encoding="utf-8"), crossing)

    def test_a_paragraph_a_code_span_crosses_out_of_is_left_and_reported(self):
        """The line after the paragraph is one word, which the filler keeps, and closes the span. The paragraph over it
        grows by a line when it is filled, and the report names the line the span is on in the filled file."""
        crossing = ("# The page names the command a reader runs once the first install is done, `tool\n"
                    "# list`.\n")
        path = self.scratch_file(self.NEIGHBOUR + "x=1\n" + crossing)
        report = self.fill(path)
        self.assertEqual(path.read_text(encoding="utf-8"), self.NEIGHBOUR_FILLED + "x=1\n" + crossing)
        self.assertIn(f"{path}:4: a code span opens here and closes on line 5", report)

    def test_a_span_that_closes_before_the_paragraph_does_not_hold_it_back(self):
        kept_and_filled = {
            "the span closes on the kept line": (
                "# print_run <verb>  -- print the command `tool run <verb>`\n" + self.NEIGHBOUR,
                "# print_run <verb>  -- print the command `tool run <verb>`\n" + self.NEIGHBOUR_FILLED),
            "a blank comment line ends the block a backtick stands in": (
                "# quote <text>  -- open the text with a ` character\n#\n" + self.NEIGHBOUR + "# A `name` ends it.\n",
                "# quote <text>  -- open the text with a ` character\n#\n"
                "# A paragraph beside it runs past the column this fill is given,\n"
                "# so the fill wraps it. A `name` ends it.\n"),
            "a fence ends the block": (
                "# ```bash\n# printf '`'\n# ```\n" + self.NEIGHBOUR + "# A `name` ends it.\n",
                "# ```bash\n# printf '`'\n# ```\n"
                "# A paragraph beside it runs past the column this fill is given,\n"
                "# so the fill wraps it. A `name` ends it.\n"),
            "the span is split inside the paragraph": (
                "# The page names `tool\n# list all` and then runs on past the column this fill is given to it.\n",
                "# The page names `tool list all` and then runs on past the column this\n# fill is given to it.\n"),
        }
        for shape, (given, expected) in kept_and_filled.items():
            with self.subTest(shape):
                path = self.scratch_file(given)
                self.assertNotIn("a code span opens here", self.fill(path))
                self.assertEqual(path.read_text(encoding="utf-8"), expected)

    def test_each_shape(self):
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        for index, (shape, (given, expected)) in enumerate(self.CASES.items()):
            with self.subTest(shape):
                path = scratch / f"case{index}.sh"
                path.write_text(given, encoding="utf-8")
                self.fill(path)
                self.assertEqual(path.read_text(encoding="utf-8"), expected or given)
                self.fill(path)
                self.assertEqual(path.read_text(encoding="utf-8"), expected or given, "a second run changed it")


class FillMarkdown(unittest.TestCase):
    """`formatters/fill-markdown.py` at 79 columns over the code spans of a page. Each fill is run a second time,
    which must leave the file as the first left it."""

    TAIL = " and then the paragraph runs on past the column that this fill is given to it.\n"
    CASES = {
        "a span keeps two spaces": (
            "The table shows `x  y` in a cell," + TAIL,
            "The table shows `x  y` in a cell, and then the paragraph runs on past\n"
            "the column that this fill is given to it.\n"),
        "a span keeps a tab, and spaces beside punctuation": (
            "The rows are `a\tb,  c.` and `;   (d)`," + TAIL,
            "The rows are `a\tb,  c.` and `;   (d)`, and then the paragraph runs on past\n"
            "the column that this fill is given to it.\n"),
        "a span moved to the next line keeps its spaces": (
            "A paragraph whose first line is full up to the place where the span named `x   y` stands.\n",
            "A paragraph whose first line is full up to the place where the span named\n"
            "`x   y` stands.\n"),
        "a span that holds a backtick": (
            "The page writes ``a `  b`` in a cell," + TAIL,
            "The page writes ``a `  b`` in a cell, and then the paragraph runs on past\n"
            "the column that this fill is given to it.\n"),
        "a split span holds one space where the line ended": (
            "- The item names `tool \n"
            "  list  all` in a list.\n"
            "\n"
            "> The quote names `tool\n"
            ">  list` in a quote.\n",
            "- The item names `tool list  all` in a list.\n"
            "\n"
            "> The quote names `tool list` in a quote.\n"),
        "spaces outside a span become one": (
            "Two  spaces, `one  span`,   three spaces, and a ` that  opens no span.\n",
            "Two spaces, `one  span`, three spaces, and a ` that opens no span.\n"),
    }

    def test_each_span(self):
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        for index, (shape, (given, expected)) in enumerate(self.CASES.items()):
            with self.subTest(shape):
                path = scratch / f"case{index}.md"
                path.write_text(given, encoding="utf-8")
                for attempt in ("the first fill", "the second fill"):
                    status, _, stderr = run("fill-markdown.py", "--checker", str(CHECKER_STUB), "--width", "79", "--",
                                            str(path))
                    self.assertEqual((status, stderr), (0, ""))
                    self.assertEqual(path.read_text(encoding="utf-8"), expected, attempt)


class FillMarkdownBreaks(unittest.TestCase):
    """Where `wrap()` of `formatters/fill-markdown.py` breaks a paragraph, at 24 columns."""

    CASES = {
        "a dash the next unit is too wide to follow": (
            "Examples: `host    port` -- `ssh -p 2222 example.org`.",
            ["Examples: `host    port`", "-- `ssh -p 2222 example.org`."]),
        "a dash that ends the paragraph": (
            "Examples: `host    port` --",
            ["Examples: `host    port` --"]),
        "a dash with a word after it": (
            "Examples: `host    port` -- as shown",
            ["Examples: `host    port`", "-- as shown"]),
    }

    def test_a_dash_is_not_left_on_a_line_of_its_own(self):
        """Markdown reads `--` alone under a line of a paragraph as the underline of a heading."""
        filler = load("fill-markdown.py")
        rules = filler.Rules(filler.tie_words(), filler.code_span_pattern(CHECKER_STUB))
        for shape, (given, expected) in self.CASES.items():
            with self.subTest(shape):
                lines, _ = filler.reflow([given], 24, rules)
                self.assertEqual(lines, expected)
                self.assertEqual(filler.reflow(lines, 24, rules)[0], expected, "a second fill changed it")


class Format(unittest.TestCase):
    """`formatters/format.sh` over a scratch repository holding one page of two over-width paragraphs."""

    FIRST = "The first paragraph of the page runs on past the column this page is given, and it stays so.\n"
    SECOND = "The second paragraph of the page runs on past the column this page is given, as the first does.\n"
    FIRST_FILLED = "The first paragraph of the page runs on past the column this page is given,\nand it stays so.\n"
    WARNING = "format: a named file is filled whole"

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        self.page = self.repo / "page.md"
        self.page.write_text(self.FIRST + "\n" + self.SECOND, encoding="utf-8")
        (self.repo / "notes.txt").write_text(self.FIRST, encoding="utf-8")
        for arguments in (["init", "-q", "-b", "main"], ["config", "user.name", "Ada Example"],
                          ["config", "user.email", "ada@example.org"], ["add", "."], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True)

    def run_format(self, *arguments: str, stderr: int = subprocess.PIPE, checker: pathlib.Path = CHECKER_STUB, **env: str):
        return subprocess.run(["bash", str(FORMATTERS / "format.sh"), "--checker", str(checker), *arguments],
                              cwd=self.repo, stdout=subprocess.PIPE, stderr=stderr, text=True, env={**os.environ, **env})

    def checker_with(self, old: str, new: str) -> pathlib.Path:
        """A checker outside the repository that differs from the stub by one replacement."""
        source = CHECKER_STUB.read_text(encoding="utf-8")
        self.assertEqual(source.count(old), 1, old)
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        (scratch / "checker.py").write_text(source.replace(old, new), encoding="utf-8")
        return scratch / "checker.py"

    def test_a_named_file_is_filled_whole_after_a_warning(self):
        (self.repo / "index.md").write_text("<!-- prose-check: ignore-file -->\n\n" + self.FIRST, encoding="utf-8")
        (self.repo / "second.md").write_text(self.FIRST, encoding="utf-8")
        completed = self.run_format("index.md", "page.md", "second.md", stderr=subprocess.STDOUT)
        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(completed.stdout.count(self.WARNING), 1, completed.stdout)
        self.assertLess(completed.stdout.index("skipped index.md (generated)"), completed.stdout.index(self.WARNING))
        self.assertLess(completed.stdout.index(self.WARNING), completed.stdout.index("page.md: 2 block(s) filled"))
        self.assertIn(self.FIRST_FILLED, self.page.read_text(encoding="utf-8"))

    def test_a_run_that_fills_no_named_file_does_not_warn(self):
        (self.repo / "index.md").write_text("<!-- prose-check: ignore-file -->\n\n" + self.FIRST, encoding="utf-8")
        for name in ("notes.txt", "index.md", "missing.md"):
            with self.subTest(name):
                completed = self.run_format(name)
                self.assertEqual((completed.returncode, completed.stderr), (0, ""), completed.stdout)
                self.assertIn(f"skipped {name}", completed.stdout)

    def test_with_no_file_named_the_paragraph_a_diff_added_is_filled(self):
        self.page.write_text(self.FIRST + "\n" + self.SECOND + "\n" + self.FIRST, encoding="utf-8")
        completed = self.run_format()
        self.assertEqual(completed.stderr, "")
        self.assertEqual(self.page.read_text(encoding="utf-8"),
                         self.FIRST + "\n" + self.SECOND + "\n" + self.FIRST_FILLED)

    def test_with_no_file_named_a_file_the_diff_only_shortened_is_left(self):
        self.page.write_text(self.FIRST, encoding="utf-8")
        (self.repo / "notes.txt").write_text("", encoding="utf-8")
        completed = self.run_format()
        self.assertEqual((completed.returncode, completed.stderr), (0, ""), completed.stdout)
        self.assertEqual(self.page.read_text(encoding="utf-8"), self.FIRST)
        self.assertIn("format: 1 file(s) outside the scope left as written", completed.stdout)
        self.assertIn("format: no file to format", completed.stdout)
        completed = self.run_format("--files")
        self.assertEqual(self.page.read_text(encoding="utf-8"), self.FIRST_FILLED, completed.stdout)

    # `the` opens the second line and the unit after it is wider than the column, so a fill leaves the word there alone;
    # an anchor line is one a fill does not wrap.
    TIE = ("The first paragraph of the page runs on past the columns this page is given, the `" + "command " * 10
           + "` in it.\n")
    TIE_FINDING = re.compile(r"^page\.md:2: tie-ending \[the\] -- .*\n    the$", re.M)
    WIDE = '<a id="here"></a>**A caption that runs on past the column this page is given, and is not wrapped.**\n'

    def test_the_closing_check_counts_each_kind_of_finding(self):
        quoted_finding = "The page admits a finding, `x.md:1: tie-ending [the]`.\n"
        for shape, text, over_width, tie_endings in (
                ("a tie ending alone", self.TIE, 0, 1), ("an over-width line alone", self.WIDE, 1, 0),
                ("both", self.TIE + "\n" + self.WIDE, 1, 1), ("a finding of another check", quoted_finding, 0, 0)):
            with self.subTest(shape):
                self.page.write_text(text, encoding="utf-8")
                completed = self.run_format("page.md")
                self.assertEqual(completed.returncode, 1 if over_width + tie_endings else 0, completed.stdout)
                self.assertIn(f"format: 1 file(s) read, {over_width} over-width line(s) left, "
                              f"{tie_endings} tie ending(s) left\n", completed.stdout)
                self.assertEqual(bool(self.TIE_FINDING.search(completed.stdout)), bool(tie_endings), completed.stdout)
                self.assertNotIn("register-verb", completed.stdout)

    def test_with_no_file_named_the_closing_check_answers_for_the_edit(self):
        """The commit holds a tie ending and an over-width line a fill leaves; the edit adds a paragraph beside them."""
        committed_page = self.TIE.replace("given, the `", "given,\nthe\n`") + "\n" + self.WIDE
        self.page.write_text(committed_page, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qam", "held"], check=True, capture_output=True)
        self.page.write_text(committed_page + "\n" + self.FIRST, encoding="utf-8")
        completed = self.run_format()
        self.assertEqual(self.page.read_text(encoding="utf-8"), committed_page + "\n" + self.FIRST_FILLED)
        self.assertEqual((completed.returncode, completed.stderr), (0, ""), completed.stdout)
        self.assertIn("0 over-width line(s) left, 0 tie ending(s) left", completed.stdout)
        for arguments in (["--files"], ["page.md"], ["--all"]):
            completed = self.run_format(*arguments)
            self.assertEqual(completed.returncode, 1, arguments)
            self.assertIn("1 over-width line(s) left, 1 tie ending(s) left", completed.stdout, arguments)

        self.page.write_text(committed_page + "\n" + self.TIE.replace("first", "third"), encoding="utf-8")
        (self.repo / "new.md").write_text(self.WIDE, encoding="utf-8")
        completed = self.run_format()
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("new.md:1: document-width", completed.stdout)
        self.assertIn("page.md:8: tie-ending [the]", completed.stdout)
        self.assertIn("1 over-width line(s) left, 1 tie ending(s) left", completed.stdout)

    def test_in_a_repository_without_a_commit_the_closing_check_reads_whole_files(self):
        shutil.rmtree(self.repo / ".git")
        subprocess.run(["git", "-C", str(self.repo), "init", "-q", "-b", "main"], check=True, capture_output=True)
        self.page.write_text(self.WIDE, encoding="utf-8")
        completed = self.run_format()
        self.assertEqual((completed.returncode, completed.stderr), (1, ""), completed.stdout)
        self.assertIn("1 file(s) read, 1 over-width line(s) left, 0 tie ending(s) left", completed.stdout)

    def test_a_checker_without_the_option_is_refused_before_a_write(self):
        checker = self.checker_with('    parser.add_argument("--tie-list")\n', "    parser.set_defaults(tie_list=None)\n")
        before = self.page.read_bytes()
        for arguments in (["page.md"], ["--all"], ["--files"], []):
            for environment in ({}, {"TMPDIR": str(self.repo / "gone")}):
                with self.subTest(arguments, **environment):
                    self.page.write_bytes(before + b"\nAn edit.\n")
                    completed = self.run_format(*arguments, checker=checker, **environment)
                    self.assertEqual(completed.returncode, 1, completed.stdout)
                    self.assertIn("error: unrecognized arguments: --tie-list\nformat: no file was written", completed.stderr)
                    self.assertIn("core does from 0.5.0 on", completed.stderr)
                    self.assertNotIn("usage:", completed.stderr)
                    self.assertEqual(self.page.read_bytes(), before + b"\nAn edit.\n")

    def test_a_closing_check_that_does_not_run_fails_the_run(self):
        """The checker answers the probe and fails on the filled page, or its stderr has no directory to go to."""
        failing = self.checker_with("    finding_count = 0\n", "    if args.wrap and args.paths != ['/dev/null']:\n"
                                    "        sys.exit('checker: broken')\n    finding_count = 0\n")
        for checker, environment, message in ((failing, {}, "format: the checker failed (exit 1): checker: broken"),
                                              (CHECKER_STUB, {"TMPDIR": str(self.repo / "gone")}, "mktemp: ")):
            with self.subTest(message):
                completed = self.run_format("page.md", checker=checker, **environment)
                self.assertEqual(completed.returncode, 1, completed.stdout)
                self.assertIn(message, completed.stderr)

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_a_config_header_is_read_whole_and_for_its_width_in_every_scope(self):
        header = self.repo / "tool.conf"
        header.write_text("# " + "x" * 80 + "\nKEY=value\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "tool.conf"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "header"], check=True, capture_output=True)
        header.write_text(header.read_text(encoding="utf-8") + "# A second comment.\n", encoding="utf-8")
        for arguments in ([], ["--files"], ["tool.conf"]):
            with self.subTest(arguments):
                completed = self.run_format("--config-header", "*.conf", *arguments)
                self.assertEqual(completed.returncode, 1, completed.stderr)
                self.assertIn("tool.conf:1: header-width", completed.stdout)
                self.assertIn("1 file(s) read, 1 over-width line(s) left, 0 tie ending(s) left", completed.stdout)


class AlignTables(unittest.TestCase):
    TABLE = "# A | B\n# --+--\n"
    ALIGNED = "# A | B\n# --+---\n"
    FENCE = "```\n# x | y\n# --+--\n```\n"

    def setUp(self):
        self.align = load("align-tables.py")

    def test_a_fence_ends_a_table_and_what_it_encloses_is_left_alone(self):
        self.assertEqual(self.align.realign(self.TABLE), (self.ALIGNED, [(1, 2)]))
        self.assertEqual(self.align.realign(self.TABLE + self.FENCE), (self.ALIGNED + self.FENCE, [(1, 2)]),
                         "a fence right after the table ends it, and the rows inside the fence are not read")
        self.assertEqual(self.align.realign(self.FENCE + self.TABLE), (self.FENCE + self.ALIGNED, [(5, 6)]),
                         "a table after a fence is read")
        self.assertEqual(self.align.realign(self.TABLE.rstrip("\n")), (self.ALIGNED.rstrip("\n"), [(1, 2)]),
                         "a table at the end of the file is read")

    def test_the_command_goes_on_to_the_next_file(self):
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        (scratch / "fenced.sh").write_text(self.TABLE + self.FENCE, encoding="utf-8")
        (scratch / "plain.sh").write_text(self.TABLE, encoding="utf-8")
        status, stdout, stderr = run("align-tables.py", "check", str(scratch / "fenced.sh"), str(scratch / "plain.sh"))
        self.assertEqual((status, stderr), (1, ""))
        self.assertIn("fenced.sh:1: table cells do not line up (lines 1-2)", stdout)
        self.assertIn("plain.sh:1: table cells do not line up (lines 1-2)", stdout)
        status, _, stderr = run("align-tables.py", "fix", str(scratch / "fenced.sh"))
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual((scratch / "fenced.sh").read_text(encoding="utf-8"), self.ALIGNED + self.FENCE)


if __name__ == "__main__":
    unittest.main()
