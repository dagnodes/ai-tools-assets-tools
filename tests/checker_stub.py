# SPDX-License-Identifier: MIT
"""Not a test: the part of `prose-check.py` the formatters read, for the tests that run one of them.

The checker ships in another repository, and `--checker` names the copy a caller pins.
"""
import re

BACKTICK_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")
