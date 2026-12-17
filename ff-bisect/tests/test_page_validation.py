#!/usr/bin/env python3
"""Unit tests for page-structure validation (task spec 15.3).

Run: python -m unittest discover -s ff-bisect/tests -p 'test_*.py'
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))

from validate_page import extract  # noqa: E402


SHELL = '<!DOCTYPE html><html><head><title>t</title></head><body><div id="wall">{}</div></body></html>'


class TestPageValidation(unittest.TestCase):
    def test_page_absent(self):
        # Placeholder only: no wall table, no replay.
        f = extract(SHELL.format("<p>built at deploy</p>"))
        self.assertFalse(f["wallInjected"])
        self.assertFalse(f["hasReplayDiv"])
        self.assertEqual(f["wallRows"], 0)

    def test_wall_without_replay(self):
        # Early valid wall: full static table but no #replay (pre-4168833c).
        rows = "".join(f"<tr><td>p{i}</td></tr>" for i in range(1200))
        f = extract(SHELL.format(f'<div class="cw-part"><table><tbody>{rows}</tbody></table></div>'))
        self.assertTrue(f["wallInjected"])
        self.assertFalse(f["hasReplayDiv"])
        # Must count plain <tr> (no id) — the old '<tr id=' counter gave 0.
        self.assertEqual(f["wallRows"], 1200)
        self.assertEqual(f["wallRowsWithId"], 0)
        self.assertEqual(f["cwPart"], 1)

    def test_full_static_table_with_replay(self):
        rows = "".join(f'<tr id="p{i}"><td>p{i}</td></tr>' for i in range(1500))
        f = extract(SHELL.format(f'<table class="cw"><tbody>{rows}</tbody></table>'
                                 '<div id="replay" hidden></div>'))
        self.assertTrue(f["wallInjected"])
        self.assertTrue(f["hasReplayDiv"])
        self.assertEqual(f["wallRows"], 1500)
        self.assertEqual(f["wallRowsWithId"], 1500)
        self.assertTrue(f["hasTable"])

    def test_virtualized_head(self):
        # Lean head: 30 rows + cw-list + wall.json attrs + ?all=1 link.
        rows = "".join(f"<tr><td>r{i}</td></tr>" for i in range(30))
        f = extract(SHELL.format(
            f'<table class="cw"><tbody>{rows}</tbody></table>'
            '<div class="cw-list"></div><noscript><a href="?all=1">all</a></noscript>'))
        self.assertTrue(f["virtualized"])
        self.assertLessEqual(f["wallRows"], 50)
        self.assertTrue(f["hasNoscriptAll1"])

    def test_cw_part_grouping(self):
        parts = "".join(
            '<div class="cw-part" style="--h:4000px"><table><tbody><tr><td>x</td></tr></tbody></table></div>'
            for _ in range(88)
        )
        f = extract(SHELL.format(parts))
        self.assertEqual(f["cwPart"], 88)
        self.assertTrue(f["wallInjected"])

    def test_head_fallback_full_wall(self):
        # A page with no wall fragment keeps the placeholder: not injected.
        f = extract(SHELL.format("<p>no fragment</p>"))
        self.assertFalse(f["wallInjected"])


if __name__ == "__main__":
    unittest.main()
