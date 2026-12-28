"""Tests of a patch series on a source tree, beyond the cases in tests/evidence/packages/kernel_patch_queue.py."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.documents import Refusal, canonical_bytes, parse_json  # noqa: E402
from ferox_image.kernel_patches import (apply_series, approved_queue, decode_series, serialize_series,  # noqa: E402
                                        tree_digest)
from ferox_image.kernel_rebase import compare_upstream, rebase  # noqa: E402

FIXTURES = ROOT / "tests/evidence/fixtures"
PATCHES, SOURCE = FIXTURES / "kernel-patches", FIXTURES / "kernel-source"
DRIVER, OPTIONS = "drivers/example/example.c", "drivers/example/Kconfig"
DECISIONS = {name: {"review": "decision", "upstream": "reference"}
             for name in ("example-timeout", "example-early", "greeting-text")}


class ReplayTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.series = decode_series((PATCHES / "series.json").read_bytes())

    def apply(self, series=None, source=SOURCE, name="work"):
        return apply_series(series or self.series, PATCHES, source, self.work / name, {"CONFIG_EXAMPLE_EARLY": "y"})

    def refused(self, action) -> list[tuple]:
        with self.assertRaises(Refusal) as caught:
            action()
        return [(item.code, item.path, item.subject) for item in caught.exception.diagnostics]

    def first(self, **values):
        return replace(self.series, patches=(replace(self.series.patches[0], **values), *self.series.patches[1:]))

    def test_an_approved_file_that_stays_the_same(self):
        self.assertEqual(self.refused(lambda: self.apply(self.first(paths=(DRIVER, "Makefile")))),
                         [("unchanged-path", "/patches/0/paths", "example-timeout")])
        self.assertEqual(list(self.work.iterdir()), [])

    def test_another_result_than_the_reviewed_one(self):
        wrong = "sha256:" + "0" * 64
        series = self.first(after=wrong)
        series = replace(series, patches=(series.patches[0], replace(series.patches[1], before=wrong),
                                          series.patches[2]))
        self.assertEqual(self.refused(lambda: self.apply(series)),
                         [("unreviewed-result", "/patches/0/after", "example-timeout")])

    def test_a_work_tree_is_never_written_over(self):
        self.apply()
        self.assertEqual(self.refused(self.apply), [("existing-work-tree", "/", None)])

    def next(self, name: str, old: str, new: str) -> Path:
        tree = self.work / "next"
        shutil.copytree(SOURCE, tree)
        text = (tree / name).read_text()
        self.assertIn(old, text)
        (tree / name).write_text(text.replace(old, new))
        return tree

    def move(self, tree: Path, series=None):
        series = series or self.series
        edits = compare_upstream(series, PATCHES, self.apply(series, name="old"), tree, self.work / "comparison")
        return edits, rebase(series, edits, "next", tree_digest(tree), DECISIONS)[0]

    def test_moved_lines_need_a_person(self):
        tree = self.next(OPTIONS, "config EXAMPLE\n", "# One more line.\nconfig EXAMPLE\n")
        self.assertEqual(self.refused(lambda: self.move(tree)),
                         [("upstream-conflict", "/patches/1", "example-early")])

    def test_another_value_in_the_same_place_needs_a_person(self):
        tree = self.next(DRIVER, "TIMEOUT 5\n", "TIMEOUT 20\n")
        self.assertIn(("upstream-conflict", "/patches/0", "example-timeout"), self.refused(lambda: self.move(tree)))

    def test_a_retired_patch_has_to_be_proven_on_each_base(self):
        tree = self.next(DRIVER, "TIMEOUT 5\n", "TIMEOUT 30\n")
        _, series = self.move(tree)
        series = replace(series, review="decision")
        self.assertEqual(decode_series(serialize_series(series)), series)
        self.assertEqual(approved_queue(series), ("example-early", "greeting-text"))
        shutil.rmtree(self.work / "old")
        later = self.work / "later"
        shutil.copytree(tree, later)
        (later / "Makefile").write_text("VERSION = 2\n")
        edits = compare_upstream(series, PATCHES, self.apply(series, tree, "old"), later, self.work / "comparison")
        again, _ = rebase(series, edits, "later", tree_digest(later), DECISIONS)
        self.assertEqual(again.patches[0].requires, ("example-timeout",))
        self.assertEqual(approved_queue(again), ("greeting-text",))

    def test_a_comparison_belongs_to_its_series(self):
        replay = self.apply()
        other = replace(self.series, label="other")
        self.assertEqual(self.refused(lambda: compare_upstream(other, PATCHES, replay, SOURCE, self.work / "x")),
                         [("unassociated-replay", "/", None)])
        self.assertEqual(self.refused(lambda: rebase(self.series, (), "next", "", {})),
                         [("unassociated-comparison", "/patches", None)])

    def test_an_id_is_either_in_the_series_or_retired(self):
        value = parse_json((PATCHES / "series.json").read_bytes())
        value["retired"] = [{"id": "greeting-text", "digest": "sha256:" + "1" * 64}]
        self.assertEqual(self.refused(lambda: decode_series(canonical_bytes(value))),
                         [("duplicate-identity", "/retired/0", "greeting-text")])


if __name__ == "__main__":
    unittest.main()
