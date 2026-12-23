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
import json
import os
import pathlib
import random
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

    LONG_WORD = "a_first_word_so_long_that_it_stands_on_a_line_of_its_own_here_too"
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
        "a tie before its object": (
            "# The helper opens the file it was given by name, and so it does not follow a link.\n"
            "x=1\n"
            "# The helper opens the file it was given by name, and that holds unless a link is there.\n",
            "# The helper opens the file it was given by name, and so it\n"
            "# does not follow a link.\n"
            "x=1\n"
            "# The helper opens the file it was given by name, and that holds\n"
            "# unless a link is there.\n"),
        "an auxiliary before a negation or limit": (
            "# The helper reads every name in the directory, and the last one is not one of them.\n"
            "x=1\n"
            "# The helper reads every name in the directory, and the last one is, not one of them.\n"
            "x=2\n"
            "# The helper reads every name in the directory, and the last one is **never** read.\n",
            "# The helper reads every name in the directory, and the last one\n"
            "# is not one of them.\n"
            "x=1\n"
            "# The helper reads every name in the directory, and the last one is,\n"
            "# not one of them.\n"
            "x=2\n"
            "# The helper reads every name in the directory, and the last one\n"
            "# is **never** read.\n"),
        "a code span whose last word is a tie word": (
            "# The parser treats the last two words of the message `option not` as a prefix.\n",
            "# The parser treats the last two words of the message\n"
            "# `option not` as a prefix.\n"),
        "a first column that ends on a tie word": (
            "# The inputs:\n"
            "#   a  the first of the inputs\n"
            "#   mode of  `tool run --verbose --width 72 --check --depth 12 --colour auto` and more\n"
            "#      of the text\n"
            "x=1\n",
            "# The inputs:\n"
            "#   a  the first of the inputs\n"
            "#   mode of  `tool run --verbose --width 72 --check --depth 12 --colour auto`\n"
            "#      and more of the text\n"
            "x=1\n"),
        "two spaces after a sentence": (
            "# The first sentence of the comment is here.  The second one follows it, and it is long.\n"
            "x=1\n"
            "# See the span `a.  b` in the text.  The first of them is not the last one here.\n"
            "# say_it [loud] <word...> : the words.  A loud one goes in capital letters.\n",
            "# The first sentence of the comment is here. The second one follows it,\n"
            "# and it is long.\n"
            "x=1\n"
            "# See the span `a.  b` in the text. The first of them is not the last\n"
            "# one here. say_it [loud] <word...> : the words. A loud one goes\n"
            "# in capital letters.\n"),
        "two spaces in a comment that holds a quotation mark": (
            "x=1\n".join(f"# {line}\n" for line in (
                "echo \"x.  y\" z.  Then more.",
                "echo \"$(echo \"x.  y\")\"",
                "echo \"\\\"x.  y\\\"\"",
                "echo $'x.  \\'y.  z'",
                "git log -S'x.  y'",
                "git log -S'.  This'",
                "grep -Fe'T.  Jones' names",
                "echo 'it'\\''s x.  y'",
                "Print `\"` before \"x.  y\" and `\"` after it.",
                "x.  y' closes here, and it's read.  The rest stays.")),
            None),
        "two spaces in a comment with a quotation mark, which is broken": (
            "# say : Usage:\n"
            "#   echo \"x.  y\"\n"
            "x=1\n"
            "# echo \"The process has finished.  Read the full report about all new warnings.\"\n"
            "x=1\n"
            "# '%s b.  c d' e.  Then more.\n"
            "x=1\n"
            "# '%s b.  c d %s'\n" % (LONG_WORD, LONG_WORD, LONG_WORD),
            "# say : Usage: echo \"x.  y\"\n"
            "x=1\n"
            "# echo \"The process has finished.  Read the full report about all new\n"
            "# warnings.\"\n"
            "x=1\n"
            "# '%s\n"
            "# b.  c d' e.  Then more.\n"
            "x=1\n"
            "# '%s\n"
            "# b.  c d\n"
            "# %s'\n" % (LONG_WORD, LONG_WORD, LONG_WORD)),
        "an apostrophe, which is no quotation mark": (
            "# It's one.  They're two.  Don't.  Run by exec'ing it.  End.\n",
            "# It's one. They're two. Don't. Run by exec'ing it. End.\n"),
        "the gap after the arguments of a contract": (
            "# run_each <name>...  -- run the command over each of the names it is given.  The first\n"
            "# failure ends it.\n"
            "x=1\n"
            "# run_each_command_of_the_table_in_order <name> <second_arguments>...  -- run each\n"
            "# of the names.\n"
            "x=1\n"
            "# stub_each <name>...  makes each of the names answer as the command does, and the\n"
            "# last one too.\n",
            "# run_each <name>...  -- run the command over each of the names it is\n"
            "# given. The first failure ends it.\n"
            "x=1\n"
            "# run_each_command_of_the_table_in_order <name>\n"
            "# <second_arguments>...  -- run each of the names.\n"
            "x=1\n"
            "# stub_each <name>...  makes each of the names answer as the command\n"
            "# does, and the last one too.\n"),
        "a cell keeps its spaces, which may be an argument's": (
            "# The inputs:\n"
            "#   mode   `tool run --all  --verbose.  --width 72 --check --depth 12 --colour auto`\n"
            "#   label  the words `a.  b` of the second one stay.  So does the gap before this.\n"
            "x=1\n"
            "# Usage:\n"
            "#   echo  \"one two.  three\" \"four five six.  seven\" \"eight nine ten.  eleven\"\n"
            "#   cat   file\n"
            "x=1\n",
            "# The inputs:\n"
            "#   mode   `tool run --all  --verbose.  --width 72 --check --depth 12 --colour auto`\n"
            "#   label  the words `a.  b` of the second one stay.  So does the gap\n"
            "#          before this.\n"
            "x=1\n"
            "# Usage:\n"
            "#   echo  \"one two.  three\" \"four five six.  seven\" \"eight nine\n"
            "#         ten.  eleven\"\n"
            "#   cat   file\n"
            "x=1\n"),
        "a fence marker that names its language after a space": (
            "# The command:\n"
            "# ``` sh\n"
            "# echo \"one two.  three\"\n"
            "# ```\n"
            "x=1\n",
            None),
        "a table a tab indents, whose rows fit": (
            "\t# The inputs:\n"
            "\t#   mode   the first of the inputs, in a row that is 72 columns wide so\n"
            "\t#          it stays\n"
            "\t#   label  the second of the inputs\n"
            "\tx=1\n",
            None),
        "a decorated header a tab indents, which fits": (
            "\t# ── A header whose rule ends at the column, a tab being one ──────────\n"
            "\tx=1\n",
            None),
        "a first column that numbers the rows": (
            "# The inputs:\n"
            "#   1.  mode   the first of the inputs.  It is long enough to be broken here once.\n"
            "#   2.  label  the second of the inputs\n"
            "x=1\n",
            "# The inputs:\n"
            "#   1.  mode   the first of the inputs.  It is long enough to be broken\n"
            "#              here once.\n"
            "#   2.  label  the second of the inputs\n"
            "x=1\n"),
        "a cell that fits under its label": (
            "# The inputs:\n"
            "#   a  the first of the inputs\n"
            "#   mode  =  `tool run --verbose --width 72 --check --depth 12 --colour auto` and more\n"
            "#      of the text\n"
            "x=1\n",
            "# The inputs:\n"
            "#   a  the first of the inputs\n"
            "#   mode  =\n"
            "#      `tool run --verbose --width 72 --check --depth 12 --colour auto`\n"
            "#      and more of the text\n"
            "x=1\n"),
        "a comment a tab indents": (
            "\t# A tab counts as one column, as the checker counts it, so this fits.\n"
            "\tx=1\n"
            "\t# A tab counts as one column, as the checker counts it, and here is one more line of the "
            "words, which fills this one column from side to side where it ends.\n",
            "\t# A tab counts as one column, as the checker counts it, so this fits.\n"
            "\tx=1\n"
            "\t# A tab counts as one column, as the checker counts it, and here is one\n"
            "\t# more line of the words, which fills this one column from side to side\n"
            "\t# where it ends.\n"),
        "the spaces after a paragraph": (
            "# The names in the file are not read here, and the names in the other one are.   \n"
            "x=1\n",
            "# The names in the file are not read here, and the names in the other\n"
            "# one are.   \n"
            "x=1\n"),
        "a phrase a table cell has no room for": (
            "# The inputs:\n"
            "#   mode    the file that the tool reads there is not `tool run --verbose --width 72 --check --depth 12 all`\n"
            "#   label   the file that the tool reads there is not `tool run --verbose --width 72 --check --depth 12 on`\n"
            "x=1\n",
            "# The inputs:\n"
            "#   mode    the file that the tool reads there is\n"
            "#           not `tool run --verbose --width 72 --check --depth 12 all`\n"
            "#   label   the file that the tool reads there\n"
            "#           is not `tool run --verbose --width 72 --check --depth 12 on`\n"
            "x=1\n"),
        "rule characters inside a code span": (
            "# The clerk sorts each letter by hand, and a letter without a stamp does not carry the `*** ... Paid:` "
            "mark.\n"
            "x=1\n"
            "# ── A banner that stays ──────\n"
            "# A paragraph after the banner.\n",
            "# The clerk sorts each letter by hand, and a letter without a stamp\n"
            "# does not carry the `*** ... Paid:` mark.\n"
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

    def scratch_file(self, text: str, name: str = "case.sh") -> pathlib.Path:
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        path = scratch / name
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

    def test_a_marker_that_is_code_in_the_language_is_left(self):
        """Each file holds lines that begin with the other languages' marker, in each shape the filler fills, and
        a comment of its own. A file whose kind knows neither marker by its syntax takes both."""
        comment = "The names in the file are read in the order of the page, and each of them once.\n"
        filled = ("The names in the file are read in the order of the page, and each\n", "of them once.\n")
        division = ("n = (8\n"
                    "     // 2 ** 2\n"
                    "     // 2 ** 1)\n"
                    "m = (8\n"
                    "     // one_name_of_a_long_operand  + another_name_of_a_long_operand + one_more\n"
                    "     // two  + 1)\n")
        directives = ("# define FIRST 1\n"
                      "# define SECOND 2\n"
                      "# define THIRD_NAME_THAT_IS_LONG   the_value_of_the_third_name + one_more_value\n"
                      "# define FOURTH   4\n")
        for name, code, marker in (("a.py", division, "#"), ("a.c", directives, "//"), ("a.cc", directives, "//")):
            with self.subTest(name):
                path = self.scratch_file(f"{code}{marker} {comment}", name)
                self.fill(path)
                expected = code + "".join(f"{marker} {line}" for line in filled)
                self.assertEqual(path.read_text(encoding="utf-8"), expected)
        for name in ("a.unknown", "a.html", "a.org", "a.sql"):
            with self.subTest(name):
                path = self.scratch_file(f"# {comment}\n// {comment}", name)
                self.fill(path)
                self.assertEqual(path.read_text(encoding="utf-8"),
                                 "\n".join("".join(f"{marker} {line}" for line in filled) for marker in ("#", "//")))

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
            ["Examples:", "`host    port` --", "`ssh -p 2222 example.org`."]),
        "a dash that ends the paragraph": (
            "Examples: `host    port` --",
            ["Examples:", "`host    port` --"]),
        "a dash that ends a paragraph of one unit": (
            "`tool run --all --quiet` --",
            ["`tool run --all --quiet` --"]),
        "a dash with room before it and not after it": (
            "Examples of the `host` -- `ssh -p 22 example.org`.",
            ["Examples", "of the `host` --", "`ssh -p 22 example.org`."]),
        "a dash with a word after it": (
            "Examples: `host    port` -- as shown",
            ["Examples: `host    port`", "-- as shown"]),
    }

    def test_a_dash_is_not_left_on_a_line_of_its_own(self):
        """Markdown reads `--` alone under a line of a paragraph as the underline of a heading."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for shape, (given, expected) in self.CASES.items():
            with self.subTest(shape):
                lines, _ = filler.reflow([given], 24, rules)
                self.assertEqual(lines, expected)
                self.assertEqual(filler.reflow(lines, 24, rules)[0], expected, "a second fill changed it")



def phrase_cases():
    """Each case of `PhraseBreaks`, as its text, the width of a page and the lines a fill leaves."""
    subject = "The names in the file"

    # At 29 columns the line has room for the subject and any one of these words, and not for the word after it.
    ties = ("not", "no", "never", "cannot", "neither", "without", "except", "unless", "until", "if", "only", "than",
            "whether")
    contractions = ("don't", "DON'T", "doesn’t", "Can't", "won't,")
    marked = ("**not**", "_not_", "(not", "\"not\"", "“not”", "‘not’", "**not", "not,", "NOT", "(the", "**of**")
    for word in ties + contractions + marked:
        yield f"{subject} {word} followed here", 29, [subject, f"{word} followed here"]
    for word in ("not.", "**not.**", "(not.)", "not?", "don't.", "knot", "n't", "`not`"):
        yield f"{subject} {word} Followed here", 30, [f"{subject} {word}", "Followed here"]

    # At 28 the line has room for the subject and a verb.
    verbs = ("am", "is", "are", "was", "were", "be", "been", "has", "have", "had", "do", "does", "did", "can", "could",
             "may", "might", "must", "shall", "should", "will", "would")
    pairs = [f"{verb} not" for verb in (*verbs, "need")] + [f"is {word}" for word in ("no", "never", "neither", "only")]
    pairs += ["IS NOT", "is **never**", "**is** not", "(is not", "“is” not", "is not,", "is not)", "is (not",
              "are not only"]
    for pair in pairs:
        yield f"{subject} {pair} read here", 28, [subject, f"{pair} read here"]
    for word, rest in (("is,", "not one here"), ("is)", "not one here"), ("is:", "not one here"),
                       ("read", "not one here"), ("is", "read whole here"), ("need", "no more here"),
                       ("need", "only one here"),
                       ("is", "`not` one here"), ("is", "`not set` here"), ("`is`", "not one here")):
        yield f"{subject} {word} {rest}", 28, [f"{subject} {word}", rest]
    yield "The names of the `file is` not one here", 28, ["The names of the `file is`", "not one here"]

    # One column at a time, to where the span alone passes the column: the verb is left behind, and the tie word is not.
    span = "`tool run --verbose`"
    for tail in ([], ["after it here"]):
        text = " ".join(["The file is not", span, *tail])
        with_verb, with_tie = len(f"is not {span}"), len(f"not {span}")
        yield text, with_verb, ["The file", f"is not {span}", *tail]
        for width in (with_verb - 1, with_tie, with_tie - 1, len(span), len(span) - 1):
            yield text, width, ["The file is", f"not {span}", *tail]
    for width in (len(f"Not {span}"), len(f"Not {span}") - 1, len(span) - 1):
        yield f"Not {span} here", width, [f"Not {span}", "here"]
    yield f"Is not {span} here", len(f"Is not {span}"), [f"Is not {span}", "here"]
    yield f"Is not {span} here", len(f"Is not {span}") - 1, ["Is", f"not {span}", "here"]
    yield "The file that is not read", len("that is not read"), ["The file", "that is not read"]
    # A chain of two pairs parts the fewest it can, and a comment's last line of one word is not read by a second fill.
    yield 'It can only be "no".', 11, ["It", "can only be", '"no".']
    yield "file is not is not file", 9, ["file", "is not is", "not file"]
    yield "Just ``a ` b`` ends", 8, ["Just", "``a ` b``", "ends"]
    # Emacs, filling by its own rules, does not end a line on a sentence one space follows.
    yield "It works. More text follows now.", 12, ["It works.", "More text", "follows now."]
    # A tab inside a span is one column, wherever the line it moves to starts.
    yield "This is not `x\ty`", 16, ["This", "is not `x\ty`"]
    yield "The file that is not read", len("that is not read") - 1, ["The file", "that is", "not read"]


# The units of a generated paragraph, each with what it is. The oracle reads these marks and not the fillers' lists.
UNITS = {"file": "", "directories": "", "last": "", "words": "", "a.": "", "is": "verb", "must": "verb",
         "the": "tie", "of": "tie", "don't": "tie", "not": "negation", "only": "negation",
         "`tool run`": "", "`tool run --all --quiet`": ""}
PAGE_UNITS = {**UNITS, "+": "block", "--": "dash"}


def paragraphs(units, count: int, seed: int):
    """`count` short paragraphs of `units`, the same ones on every run, each with a width."""
    source = random.Random(seed)
    for _ in range(count):
        words = [source.choice(["file", "directories"]), *source.choices(list(units), k=source.randint(2, 7))]
        yield words, source.randint(8, 30)


def layout_cost(lines, width: int, page: bool):
    """How far `lines`, each a list of units, are from the order the fillers state, the strongest rule first:
    the forbidden breaks, the columns past the width, the verbs parted from their negation, and the lines' lengths,
    where a longer line before a shorter one is better."""
    forbidden, parted = 0, 0
    for above, below in zip(lines, lines[1:]):
        last, first = PAGE_UNITS[above[-1]], PAGE_UNITS[below[0]]
        # On a page, one `--` alone is a heading's underline and more of them are a thematic break.
        forbidden += last in ("tie", "negation") or first == "block" or (page and set(below) == {"--"})
        parted += last == "verb" and first == "negation"
    lengths = [len(" ".join(line)) for line in lines]
    return forbidden, sum(max(0, length - width) for length in lengths), parted, [-length for length in lengths]


def best_cost(words, width: int, page: bool):
    """The least cost over every way to break `words` into lines."""
    layouts = []
    for choice in range(2 ** (len(words) - 1)):
        lines = [[words[0]]]
        for index, word in enumerate(words[1:]):
            if choice >> index & 1:
                lines.append([word])
            else:
                lines[-1].append(word)
        layouts.append(layout_cost(lines, width, page))
    return min(layouts)


def as_units(lines, words):
    """The filled `lines` as lists of units, `words` being the units in order; None where a line does not hold them."""
    remaining, out = list(words), []
    for line in lines:
        out.append([])
        while remaining and " ".join(out[-1]) != line:
            out[-1].append(remaining.pop(0))
        if " ".join(out[-1]) != line:
            return None
    return None if remaining else out


class PhraseBreaks(unittest.TestCase):
    """Where the fillers break a line beside a tie word, an auxiliary verb and a code span. Each fill is run a second
    time, which must leave the lines as the first left them."""

    def test_a_page(self):
        """Each case as a paragraph, and under each prefix a page has, which counts on every line."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for text, width, paragraph in phrase_cases():
            for first, cont in (("", ""), ("- ", "  "), ("> ", "> "), ("> > ", "> > ")):
                expected = [(cont if index else first) + line for index, line in enumerate(paragraph)]
                with self.subTest(first + text, width=width):
                    lines, _ = filler.reflow([first + text], width + len(first), rules)
                    self.assertEqual(lines, expected)
                    self.assertEqual(filler.reflow(lines, width + len(first), rules)[0], expected,
                                     "a second fill changed it")

    def filled_comments(self, texts, width: int):
        """The lines the comment filler leaves of each text, after one fill and after a second. A comment is filled
        at two columns more, which its `# ` takes."""
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        path = scratch / "comments.sh"
        path.write_text("x=1\n".join(f"# {text}\n" for text in texts), encoding="utf-8")
        for attempt in ("the first fill", "the second fill"):
            subprocess.run(["bash", str(FORMATTERS / "fill-comments.sh"), "--width", str(width + 2), "--", str(path)],
                           check=True, capture_output=True)
            comments = path.read_text(encoding="utf-8").split("x=1\n")
            self.assertEqual(len(comments), len(texts))
            self.assertEqual({line[:2] for comment in comments for line in comment.splitlines()}, {"# "})
            yield attempt, [[line[2:] for line in comment.splitlines()] for comment in comments]

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_a_comment(self):
        by_width: dict = {}
        for text, width, expected in phrase_cases():
            by_width.setdefault(width, []).append((text, expected))
        for width, cases in by_width.items():
            for attempt, comments in self.filled_comments([text for text, _ in cases], width):
                for (text, expected), lines in zip(cases, comments):
                    with self.subTest(text, width=width, attempt=attempt):
                        self.assertEqual(lines, expected)

    def assert_best(self, lines, words, width: int, page: bool):
        units = as_units(lines, words)
        self.assertIsNotNone(units, lines)
        self.assertEqual(layout_cost(units, width, page), best_cost(words, width, page), lines)

    def test_no_other_layout_of_a_page_paragraph_is_better(self):
        """Every way to break a short paragraph is tried, by rules written apart from the filler's."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for words, width in paragraphs(PAGE_UNITS, 4000, seed=1):
            with self.subTest(" ".join(words), width=width):
                lines, _ = filler.reflow([" ".join(words)], width, rules)
                self.assert_best(lines, words, width, page=True)
                self.assertEqual(filler.reflow(lines, width, rules)[0], lines, "a second fill changed it")

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_no_other_layout_of_a_comment_paragraph_is_better(self):
        """As for a page, and the two fillers write the same lines."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for width in (12, 19, 27):
            cases = [words for words, _ in paragraphs(UNITS, 250, seed=width)]
            for attempt, comments in self.filled_comments([" ".join(words) for words in cases], width):
                for words, lines in zip(cases, comments):
                    with self.subTest(" ".join(words), width=width, attempt=attempt):
                        self.assert_best(lines, words, width, page=False)
                        self.assertEqual(filler.reflow([" ".join(words)], width, rules)[0], lines)

    # What each width would break by the shared rules puts a dash alone or a marker first on a line of the page.
    ON_A_PAGE = (
        ("The total number of entries left in the queue after the last operation is not 1 + 2 but 12.", 79,
         ["The total number of entries left in the queue after the last operation", "is not 1 + 2 but 12."]),
        ("It is not x -- the file", 8, ["It is", "not x --", "the file"]),
        ("- + file directories words", 18, ["- + file", "  directories", "  words"]),
        ("--- is not x", 8, ["--- is", "not x"]),
        ("- --- is not x", 10, ["- --- is", "  not x"]),
        ("-- -- abc", 8, ["--", "-- abc"]),
        ("- - - x y", 5, ["- - - x", "  y"]),
        ("> [!NOTE] is not set.", 13, ["> [!NOTE] is", "> not set."]),
        ("file not file -- directories", 10, ["file", "not file --", "directories"]),
        ("file is not file -- directories", 11, ["file is", "not file --", "directories"]),
        ("It is not x # y", 8, ["It is", "not x #", "y"]),
        ("It is not XML <?x?> text", 10, ["It is", "not XML <?x?>", "text"]),
        ("It is not XML [a]: x", 10, ["It is", "not XML [a]:", "x"]),
    )

    def test_a_break_does_not_turn_the_text_of_a_page_into_another_block(self):
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for text, width, expected in self.ON_A_PAGE:
            with self.subTest(text):
                lines, _ = filler.reflow([text], width, rules)
                self.assertEqual(lines, expected)
                self.assertEqual(filler.reflow(lines, width, rules)[0], expected, "a second fill changed it")

    MARKERS = ("#", "######", "-", "*", "+", "1.", "1)", ">", "|", "```", "~~~", "***", "---", "* * *", "- - -",
               "-- --", "--", "===", "<!-- y -->", "<!x>", "<?x?>", "<a", "</a>", "[y]:", "[!NOTE]")

    def test_a_marker_in_the_text_is_not_read_back_as_a_block(self):
        """The first paragraph is filled alone, and the page is read again: the same paragraphs, each word in them."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)

        def paragraphs_of(page):
            return [(first, filler.join_run_lines(text)) for _, _, first, _, text in filler.runs(page)]

        for marker in self.MARKERS:
            for text in (f"It is not x {marker} y", f"It is not x {marker}", f"{marker} is not x", f"{marker} x y z"):
                for prefix in ("", "- ", "> "):
                    page = [prefix + text, "", "The paragraph after it."]
                    for width in range(4, 20):
                        with self.subTest(prefix + text, width=width):
                            filled, _ = filler.reflow(page, width, rules, [(1, 1)])
                            self.assertEqual(paragraphs_of(filled), paragraphs_of(page), filled)

    def test_a_fill_neither_makes_nor_breaks_an_ignore_marker(self):
        """The marker takes its line out of the paragraph and out of the check. A paragraph a fill would make one
        in stays as written, and so does a line that has one, a list item's first line included."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for page in (["A long text here prose-check:", "ignore next words"],
                     ["`prose-check:", "ignore` in a span"],
                     ["- An item. <!-- prose-check:", "  ignore --> next words"],
                     ["A long text here with its own prose-check: ignore", "next words"],
                     ["- An item with its own. <!-- prose-check: ignore -->"],
                     ["> A quote with its own. <!-- prose-check: ignore -->"]):
            for width in (19, 79):
                with self.subTest(page[0], width=width):
                    self.assertEqual(filler.reflow(page, width, rules)[0], page)
        item = ["- An item with its own. <!-- prose-check: ignore -->", "  The rest of the item is filled on its own."]
        self.assertEqual(filler.reflow(item, 30, rules)[0],
                         [item[0], "  The rest of the item is", "  filled on its own."])

    def test_a_line_break_that_two_spaces_make_stays(self):
        """Such a line stays as written, a list item's first line included, and the lines after it are filled."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        rest = "The rest of the text is filled on its own."
        for first, cont in (("", ""), ("- ", "  "), ("1. ", "   "), ("  * ", "    "), ("> ", "> ")):
            with self.subTest(first):
                page = [f"{first}**A label**  ", cont + rest]
                expected = [page[0], f"{cont}The rest of the text", f"{cont}is filled on its own."]
                self.assertEqual(filler.reflow(page, len(cont) + 22, rules)[0], expected)
                again, _ = filler.reflow(expected, len(cont) + 22, rules)
                self.assertEqual(again, expected, "a second fill changed it")

    def test_a_line_end_that_keeps_the_text_from_being_a_block_stays(self):
        """Joined, the two lines of each would be the definition of a link."""
        filler = load("fill-markdown.py")
        rules = filler.read_rules(CHECKER_STUB)
        for page in (["[x", "y]: z"], ["> [x", "> y]: z"], ["- [x", "  y]: z"]):
            with self.subTest(page[0]):
                self.assertEqual(filler.reflow(page, 79, rules)[0], page)
        self.assertEqual(filler.reflow(["[one", "two]: rest here"], 9, rules)[0], ["[one", "two]:", "rest here"])
        # The `--` may not stand alone, and joined to the line before it the item would hold another: no way is left.
        page = ["- -", "  --"]
        self.assertEqual(filler.reflow(page, 79, rules), (page, 0))

    def test_words_no_line_may_start_on_are_passed_over(self):
        """Each `+` would open a list, so the text before the last word is one line. It is found without reading
        a line for every pair of them, which takes minutes for a few thousand."""
        filler = load("fill-markdown.py")
        read = []
        opens_block = filler.opens_block
        filler.opens_block = lambda line: read.append(line) or opens_block(line)
        text = "head " + "+ " * 300 + "end"
        lines, _ = filler.reflow([text], 79, filler.read_rules(CHECKER_STUB))
        self.assertEqual(lines, [text[:-4], "end"])
        self.assertLess(len(read), 300)

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_filling_a_comment_by_hand_gives_the_lines_of_a_batch_run(self):
        """`M-q` in an editor, in every fixed case, with the editor's own setting for the space after a sentence."""
        by_width: dict = {}
        for text, width, expected in phrase_cases():
            by_width.setdefault(width, []).append((text, expected))
        by_width[40] = [("The first sentence is here.  The second one follows it, and it is not a short one.",
                         ["The first sentence is here. The second", "one follows it, and it is not a short", "one."])]
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        for width, cases in by_width.items():
            (scratch / f"{width}.sh").write_text("x=1\n".join(f"# {text}\n" for text, _ in cases), encoding="utf-8")
        fill = ("(dolist (file (directory-files default-directory t \"sh$\"))"
                " (with-current-buffer (find-file-noselect file)"
                " (setq fill-column (+ 2 (string-to-number (file-name-base file))))"
                " (while (re-search-forward \"^# .\" nil t) (fill-paragraph) (re-search-forward \"^x=1\" nil 1))"
                " (save-buffer)))")
        subprocess.run(["emacs", "--batch", "-Q", "-l", str(FORMATTERS / "emacs" / "ai-tools-fill.el"), "--eval", fill],
                       check=True, capture_output=True, cwd=scratch)
        for width, cases in by_width.items():
            filled = (scratch / f"{width}.sh").read_text(encoding="utf-8").split("x=1\n")
            for (text, expected), comment in zip(cases, filled):
                with self.subTest(text, width=width):
                    self.assertEqual(comment.splitlines(), [f"# {line}" for line in expected])

    def filled_by_hand(self, name: str, text: str, column: int, line: int, at: int) -> str:
        """`text` as a file of the name, after the key `M-q` with point on the line, at the column `at` of it."""
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        path = scratch / name
        path.write_text(text, encoding="utf-8")
        fill = (f"(with-current-buffer (find-file-noselect {json.dumps(str(path))}) (setq fill-column {column})"
                f" (forward-line {line - 1}) (move-to-column {at})"
                " (call-interactively (key-binding (kbd \"M-q\"))) (save-buffer))")
        subprocess.run(["emacs", "--batch", "-Q", "-l", str(FORMATTERS / "emacs" / "ai-tools-fill.el"), "--eval", fill],
                       check=True, capture_output=True)
        return path.read_text(encoding="utf-8")

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_filling_by_hand_takes_the_paragraph_at_point_and_no_other_text(self):
        text = "The names in the file are read in the order of the page"
        filled = ["The names in the file are read", "in the order of the page."]
        for name in ("a.sh", "b.py", "c.conf"):
            for at in (4, 5, 6, 20):  # before the marker, on it, after it, and in the text
                with self.subTest(name, at=at):
                    given = f"x = 1\n    # {text}.\ny = 1\n    # {text}.\n"
                    self.assertEqual(self.filled_by_hand(name, given, 36, 2, at), given.replace(
                        f"    # {text}.\n", "".join(f"    # {line}\n" for line in filled), 1))
        for name, given, line, expected in (
                ("lisp.el", f";; {text}.\n(x)\n", 1, "".join(f";; {line}\n" for line in filled) + "(x)\n"),
                ("span.el", ";; The names in the file are `read once` here.\n(x)\n", 1,
                 ";; The names in the file are\n;; `read once` here.\n(x)\n"),
                ("contract.sh", "# The names in it.\n# args:  the names\n# More of it.\n", 2, None),
                ("blank.sh", "# The names in it.\n#\n# args:  the names\n", 2, None),
                ("quoted.sh", f'x="a\n# {text}.\ny=1\nz=1"\n', 2, None)):
            with self.subTest(name):
                self.assertEqual(self.filled_by_hand(name, given, 36, line, 5), expected or given)

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_a_line_that_is_no_comment_of_the_language_is_left_to_the_editor(self):
        """In a shell file the second line of this is a contract and stays. A text file has no comments."""
        given = "# The names in it.\n# args:  the names\n"
        self.assertEqual(self.filled_by_hand("names.sh", given, 60, 2, 5), given)
        self.assertNotEqual(self.filled_by_hand("names.txt", given, 60, 2, 5), given)

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_by_hand_the_language_decides_which_marker_opens_a_comment(self):
        """A line of code or data that starts with the other marker stays: Emacs would join it to the lines around it.
        C reads `//` as a comment, although the comment Emacs inserts there is a `/*`."""
        for name, given, line in (("code.py", "n = (8\n     // 2 ** 2\n     // 2 ** 1)\n", 2),
                                  ("beside.py", "n = (8  # bytes\n     // 2)\n", 2),
                                  ("string.py", 's = """\n// x\n"""\n', 2),
                                  ("heredoc.sh", "cat <<EOF\n// x\nEOF\necho ok\n", 2)):
            with self.subTest(name):
                self.assertEqual(self.filled_by_hand(name, given, 79, line, 5), given)
        contract = "// The names in it.\n// args:  the names\n"
        self.assertEqual(self.filled_by_hand("contract.c", contract, 79, 2, 5), contract)
        self.assertEqual(self.filled_by_hand("comment.c", "// One is here.  Two is not.\n", 79, 1, 5),
                         "// One is here. Two is not.\n")

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_filling_a_marked_region_by_hand_is_left_to_the_editor(self):
        scratch = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch)
        path = scratch / "a.sh"
        path.write_text("# One name.\n# args:  two names\n", encoding="utf-8")
        fill = (f"(with-current-buffer (find-file-noselect {json.dumps(str(path))}) (transient-mark-mode 1)"
                " (push-mark (point-min) t t) (goto-char (1- (point-max))) (fill-paragraph nil t) (save-buffer))")
        subprocess.run(["emacs", "--batch", "-Q", "-l", str(FORMATTERS / "emacs" / "ai-tools-fill.el"), "--eval", fill],
                       check=True, capture_output=True)
        self.assertNotIn("\n# args:", path.read_text(encoding="utf-8"))

    def test_a_page_reads_a_code_span_as_one_unit(self):
        """In a comment the last word of a span is read as prose, by the filler as by the checker."""
        filler = load("fill-markdown.py")
        text = "The names in `option not` followed here"
        lines, _ = filler.reflow([text], 28, filler.read_rules(CHECKER_STUB))
        self.assertEqual(lines, ["The names in `option not`", "followed here"])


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

    # An anchor line is one a fill leaves as written.
    TIE = '<a id="there"></a>The first caption ends its line on the\nword that the next line completes.\n'
    TIE_FINDING = re.compile(r"^page\.md:1: tie-ending \[the\] -- .*\n    <a id=.*on the$", re.M)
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

    # Each paragraph holds a link or a span too wide to share a line with the tie word before it.
    TIE_BEFORE_A_LINK = (
        ("The museum keeps its opening hours up to date on the [visitor page][hour],",
         "revised again, printed",
         "at [https://example.org/harbour/museum/rooms/upper-floor/maps/of-the-coasts][h2]."),
        ("One key opens each of the two sheds behind the garden wall: the larger",
         "`shed-with-the-green-doors`,",
         "from [the-garden](https://example.org/harbour/museum/rooms/upperss),",
         "which `head-keeper` looks after, and `shed-by-the-water`, where the crew",
         "who dig, mow and weed keep boots,",
         "from [garden-tools](https://example.org/harbour/museum/rooms/upper-floor/mapss),",
         "which no visitor here asks about."),
        ("**Boats and oars are lent by the harbour office, one set to each cottage.**",
         "A boat, say",
         "as [`heron`](https://example.org/harbour/museum/rooms/upper-floor/maps/of-thes),",
         "is a light one; rowing it out does not change what the other crew can use."),
        ("[the-long-answer](NOTES.md#the-long-answer), and a story which goes with it is",
         "the [`history-of-the-lighthouse`](https://example.org/harbour/museum/rooms/upper-floor/"
         "maps/of-the-coast/and/the-islands/drawn-by-hand/hars)",
         "part of the island set"),
    )

    def test_a_page_keeps_a_tie_word_with_a_link_too_wide_for_the_line(self):
        """The checker does not measure a page's line of two units, so the run is clean."""
        filled = "\n\n".join("\n".join(lines) for lines in self.TIE_BEFORE_A_LINK) + "\n"
        self.page.write_text("\n\n".join(" ".join(lines) for lines in self.TIE_BEFORE_A_LINK) + "\n", encoding="utf-8")
        for attempt in ("the first fill", "the second fill"):
            completed = self.run_format("page.md")
            self.assertEqual(self.page.read_text(encoding="utf-8"), filled, attempt)
            self.assertEqual(completed.returncode, 0, completed.stdout)
            self.assertIn("0 over-width line(s) left, 0 tie ending(s) left", completed.stdout)

    def test_a_quote_mark_or_a_list_marker_counts_as_a_unit_of_the_line_it_opens(self):
        """The checker measures a line of three units, so only a line of the text alone, or under spaces, passes."""
        span = "`" + "x" * 76 + "`"
        for text, over_width in ((f"The name is not {span}.\n", 0), (f"- The name is not {span}.\n", 0),
                                 (f"> not {span}\n", 1), (f"- not {span}\n", 1)):
            with self.subTest(text):
                self.page.write_text(text, encoding="utf-8")
                completed = self.run_format("page.md")
                self.assertIn(f"{over_width} over-width line(s) left, 0 tie ending(s) left", completed.stdout)
                self.assertEqual(completed.returncode, over_width, completed.stdout)

    def test_a_dash_that_closes_a_line_leaves_the_verb_behind(self):
        above, below = "`" + "a" * 70 + "`", "`" + "b" * 73 + "`"
        self.page.write_text(f"The file is not {above} -- the {below}\n", encoding="utf-8")
        completed = self.run_format("page.md")
        self.assertEqual(self.page.read_text(encoding="utf-8"), f"The file is\nnot {above} --\nthe {below}\n")
        self.assertEqual(completed.returncode, 0, completed.stdout)

    @unittest.skipUnless(shutil.which("emacs"), "emacs is not installed")
    def test_a_comment_keeps_the_tie_word_and_the_checker_reports_the_width(self):
        """A comment is read as written, so its line is measured however few units it holds."""
        span = "`" + "x" * 114 + "`"
        source = self.repo / "tool.sh"
        source.write_text(f"# The signature is not {span} here.\nx=1\n", encoding="utf-8")
        completed = self.run_format("tool.sh")
        self.assertEqual(source.read_text(encoding="utf-8"),
                         f"# The signature is\n# not {span}\n# here.\nx=1\n")
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("tool.sh:2: comment-width [122>120]", completed.stdout)
        self.assertIn("1 over-width line(s) left, 0 tie ending(s) left", completed.stdout)

    def test_with_no_file_named_the_closing_check_answers_for_the_edit(self):
        """The commit holds a tie ending and an over-width line a fill leaves; the edit adds a paragraph beside them."""
        committed_page = self.TIE + "\n" + self.WIDE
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
        self.assertIn("page.md:6: tie-ending [the]", completed.stdout)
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
