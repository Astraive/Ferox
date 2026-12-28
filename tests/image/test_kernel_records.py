"""Tests of the kernel records, their readers and the patch series."""
from dataclasses import replace
from pathlib import Path
import gzip
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import kernel, kernel_patches  # noqa: E402
from ferox_image.documents import Refusal, canonical_bytes, parse_json  # noqa: E402

RECORDS = ROOT / "image/kernel"
FIXTURES = ROOT / "tests/evidence/fixtures"
DIGEST = "sha256:" + "1" * 64


class RefusalCase(unittest.TestCase):
    def refused(self, action) -> list[tuple[str, str, str | None]]:
        with self.assertRaises(Refusal) as caught:
            action()
        return [(item.code, item.path, item.subject) for item in caught.exception.diagnostics]


class CommittedRecordsTest(RefusalCase):
    """A change of the locked kernel, its configuration or its review must not pass unnoticed."""

    def test_the_records_agree_with_the_input_lock(self):
        run = subprocess.run([sys.executable, "-B", ROOT / "scripts/kernel-records.py", "check"], capture_output=True,
                             text=True, check=False)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertIn("stock-kernel-eligible", run.stdout)

    def test_spelling(self):
        series = (RECORDS / "patch-series.json").read_bytes()
        self.assertEqual(kernel_patches.serialize_series(kernel_patches.decode_series(series)), series)
        differences = (RECORDS / "config-differences.txt").read_bytes()
        self.assertEqual(kernel.write_differences(kernel.read_differences(differences)), differences)

    def test_every_exclusion_is_used(self):
        review = kernel.decode_review((RECORDS / "review.json").read_bytes())
        reasons = kernel.explain(kernel.read_differences((RECORDS / "config-differences.txt").read_bytes()), review)
        self.assertEqual({exclusion.reason for exclusion in review.exclusions},
                         {name for row in reasons if row.kind == "exclusion" for name in row.names})


class BaselineTest(RefusalCase):
    def setUp(self):
        self.value = parse_json((RECORDS / "baseline.json").read_bytes())
        self.baseline = kernel.decode_baseline(canonical_bytes(self.value))

    def test_wrong_fields_are_named(self):
        self.value["build"]["modules"] = "6574"
        self.value["sources"][1]["digest"] = "md5:00"
        del self.value["sources"][0]["key"]
        self.assertEqual(self.refused(lambda: kernel.decode_baseline(canonical_bytes(self.value))), [
            ("wrong-type", "/build/modules", None), ("missing-field", "/sources/0/key", None),
            ("unsupported-digest-algorithm", "/sources/1/digest", None)])

    def test_the_review_text_is_not_part_of_the_identity(self):
        self.assertEqual(replace(self.baseline, review=kernel.Review("a", "b")).identity, self.baseline.identity)
        self.assertNotEqual(replace(self.baseline, tree=DIGEST).identity, self.baseline.identity)

    def test_a_derivative_of_something_else_is_refused(self):
        other = replace(self.baseline, tree=DIGEST, derivedFrom=DIGEST)
        self.assertEqual(self.refused(lambda: kernel.compare(self.baseline, other))[0][0], "wrong-derivation")
        self.assertEqual(kernel.compare(self.baseline, self.baseline)["relation"], "reviewed-baseline")


class ConfigurationTest(RefusalCase):
    def test_options(self):
        data = b'#\n# A title\n#\nCONFIG_A=y\n# CONFIG_B is not set\nCONFIG_C="x y"\nCONFIG_D=0x10\n\n'
        self.assertEqual(kernel.read_options(data),
                         {"CONFIG_A": "y", "CONFIG_B": "n", "CONFIG_C": '"x y"', "CONFIG_D": "0x10"})
        self.assertEqual(self.refused(lambda: kernel.read_options(b"CONFIG_A=y\n# CONFIG_A is not set\n")),
                         [("duplicate-option", "/2", "CONFIG_A")])
        self.assertEqual(self.refused(lambda: kernel.read_options(b"A=y\n")), [("invalid-configuration", "/1", None)])

    def test_the_configuration_inside_a_kernel(self):
        image = b"code IKCFG_ST" + gzip.compress(b"CONFIG_A=y\n") + b"IKCFG_ED more code"
        self.assertEqual(kernel.embedded_configuration(image), b"CONFIG_A=y\n")
        self.assertEqual(self.refused(lambda: kernel.embedded_configuration(b"code"))[0][0], "missing-configuration")

    def test_differences(self):
        made = kernel.make_differences(b"CONFIG_A=y\nCONFIG_B=y\n", b"CONFIG_B=m\nCONFIG_A=y\nCONFIG_C=1\n",
                                       {"CONFIG_A": "a/Kconfig", "CONFIG_B": "b/Kconfig", "CONFIG_C": "a/Kconfig"})
        self.assertEqual([(row.option, row.default, row.effective, row.definition) for row in made.rows],
                         [("CONFIG_C", "n", "1", "a/Kconfig"), ("CONFIG_B", "y", "m", "b/Kconfig")])
        self.assertEqual(kernel.read_differences(kernel.write_differences(made)), made)
        self.assertEqual(self.refused(lambda: kernel.read_differences(b"CONFIG_A\n"))[0][0], "unknown-kind")


class ReviewTest(RefusalCase):
    def setUp(self):
        self.value = parse_json((RECORDS / "review.json").read_bytes())
        self.differences = kernel.read_differences((RECORDS / "config-differences.txt").read_bytes())

    def review(self) -> kernel.KernelReview:
        return kernel.decode_review(canonical_bytes(self.value))

    def test_a_difference_without_a_reason(self):
        self.value["exclusions"] = [row for row in self.value["exclusions"]
                                    if "drivers/virtio/" not in row["definitions"]]
        found = self.refused(lambda: kernel.explain(self.differences, self.review()))
        self.assertEqual({code for code, _, _ in found}, {"unexplained-difference"})
        self.assertIn("CONFIG_VIRTIO_BALLOON", {subject for _, _, subject in found})

    def test_a_directory_does_not_cover_its_namesakes(self):
        self.value["exclusions"] = [{"definitions": ["net"], "reason": "a file, not a directory"}]
        found = {subject for _, _, subject in self.refused(lambda: kernel.explain(self.differences, self.review()))}
        self.assertIn("CONFIG_6LOWPAN", found)

    def test_another_configuration_has_no_review(self):
        self.value["configuration"] = DIGEST
        self.assertEqual(self.refused(lambda: kernel.explain(self.differences, self.review()))[0][0],
                         "unreviewed-configuration")

    def test_a_target_that_the_configuration_cannot_serve(self):
        options = kernel.read_options((RECORDS / "config.x86_64").read_bytes())
        del self.value["facilities"][9]["modules"]["CONFIG_ISO9660_FS"]
        review = self.review()
        self.assertEqual(review.facilities[9].id, "live-root")
        self.assertEqual(self.refused(lambda: kernel.trace(review, options | {"CONFIG_VIRTIO_BLK": "n"},
                                                           "x86-64-qemu-uefi-kvm")),
                         [("missing-module", "/facilities/live-root/modules", "CONFIG_ISO9660_FS"),
                          ("missing-facility", "/facilities/virtio-disk/options", "CONFIG_VIRTIO_BLK")])

    def test_wrong_entries(self):
        self.value["targets"][0]["needs"].append("sound")
        self.value["overrides"] = [{"option": "CONFIG_A", "value": "y"}]
        self.assertEqual(self.refused(self.review), [("unexplained-override", "/overrides/0/option", "CONFIG_A"),
                                                     ("unknown-facility", "/targets/0/needs", "sound")])

    def test_an_override_entry_must_match_the_configuration(self):
        entry = kernel.Override("CONFIG_A", "m", None, "not needed")
        self.assertEqual(self.refused(lambda: kernel.explain_overrides({}, {"CONFIG_A": "y"}, (entry,))),
                         [("override-mismatch", "/overrides", "CONFIG_A")])

    def test_the_kernels_entry_cannot_switch_its_checks_off(self):
        baseline = kernel.decode_baseline((RECORDS / "baseline.json").read_bytes())
        entry = self.value["distribution"][0]
        entry["shipped"] = "true"
        self.assertEqual(self.refused(self.review), [("wrong-type", "/distribution/0/shipped", "kernel-package")])
        entry["shipped"] = False
        self.assertEqual(self.refused(lambda: kernel.distribution_worksheet(baseline, self.review())),
                         [("conflicting-entry", "/distribution", "kernel-package")])
        entry.update(shipped=True, correspondingSource=["kernel-package"])
        self.assertEqual(self.refused(self.review),
                         [("own-source", "/distribution/0/correspondingSource", "kernel-package")])

    def test_a_source_without_an_entry_is_an_obligation(self):
        baseline = kernel.decode_baseline((RECORDS / "baseline.json").read_bytes())
        del self.value["distribution"][5]
        self.assertEqual([row["missing"] for row in kernel.distribution_worksheet(baseline, self.review())["obligations"]],
                         ["source item license-text"])

    def test_a_part_without_an_entry(self):
        baseline = kernel.decode_baseline((RECORDS / "baseline.json").read_bytes())
        self.value["distribution"][1]["identity"] = DIGEST
        del self.value["distribution"][2]
        self.assertEqual(self.refused(lambda: kernel.distribution_worksheet(baseline, self.review())),
                         [("identity-mismatch", "/distribution", "upstream-release"),
                          ("missing-disposition", "/distribution", "arch-patch")])


class SeriesTest(RefusalCase):
    def setUp(self):
        self.value = parse_json((FIXTURES / "kernel-patches/series.json").read_bytes())
        self.options = {"CONFIG_EXAMPLE_EARLY": "y"}

    def series(self) -> kernel_patches.Series:
        return kernel_patches.decode_series(canonical_bytes(self.value))

    def test_a_patch_that_needs_a_held_patch_is_held(self):
        del self.value["patches"][0]["admission"]["review"]
        self.assertEqual([verdict.missing for verdict in kernel_patches.assess(self.series())],
                         [("/admission/review",), ("prerequisite example-timeout",), ()])

    def test_unknown_and_own_prerequisites(self):
        self.value["patches"][0]["requires"] = ["example-timeout", "nowhere"]
        self.assertEqual(self.refused(self.series),
                         [("unsatisfied-prerequisite", "/patches/0/requires", "example-timeout")] * 2)

    def test_a_patch_file_outside_the_directory(self):
        self.value["patches"][0]["path"] = "../secret.patch"
        self.assertEqual(self.refused(self.series), [("invalid-value", "/patches/0/path", "example-timeout")])

    def test_two_patches_with_opposite_needs(self):
        self.value["patches"][2]["configuration"] = {"CONFIG_EXAMPLE_EARLY": "n"}
        self.assertEqual(self.refused(lambda: kernel_patches.map_configuration(self.series(), self.options)),
                         [("contradictory-configuration", "/patches/2/configuration/CONFIG_EXAMPLE_EARLY",
                           "CONFIG_EXAMPLE_EARLY")])

    def test_a_needed_change_must_be_declared(self):
        self.assertEqual(self.refused(lambda: kernel_patches.map_configuration(self.series(), {}))[0][0],
                         "undeclared-override")

    def test_a_series_with_patches_is_not_no_change(self):
        baseline = kernel.decode_baseline((RECORDS / "baseline.json").read_bytes())
        self.assertEqual(self.refused(lambda: kernel_patches.no_change(self.series(), baseline))[0][0],
                         "series-not-empty")
        self.value["patches"] = []
        self.assertEqual(self.refused(lambda: kernel_patches.no_change(self.series(), baseline))[0][0],
                         "rebase-review-required")

    def test_the_tree_digest_sees_content_names_kinds_and_links(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory) / "tree"
            tree.mkdir()
            seen = [kernel_patches.tree_digest(tree)]
            steps = (lambda: (tree / "a").write_text("1"), lambda: (tree / "a").write_text("2"),
                     lambda: (tree / "a").chmod(0o755), lambda: (tree / "a").rename(tree / "b"),
                     lambda: (tree / "c").symlink_to("b"), lambda: (tree / "d").symlink_to("."))
            for step in steps:
                step()
                seen.append(kernel_patches.tree_digest(tree))
            self.assertEqual(len(set(seen)), len(steps) + 1)

    def test_a_patch_that_does_not_apply_leaves_no_work_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory) / "work"
            self.value["patches"] = self.value["patches"][1:2]
            self.value["patches"][0] |= {"requires": [], "before": self.value["base"]["tree"]}
            series = self.series()
            broken = Path(directory) / "example-early.patch"
            broken.write_bytes((FIXTURES / "kernel-patches/example-early.patch").read_bytes().replace(
                b" int example_start(void)", b" int another_start(void)"))
            series = replace(series, patches=(replace(series.patches[0], digest=kernel.sha256(broken.read_bytes())),))
            self.assertEqual(self.refused(lambda: kernel_patches.apply_series(
                series, Path(directory), FIXTURES / "kernel-source", work, self.options)),
                             [("patch-does-not-apply", "/patches/0", "example-early")])
            self.assertFalse(work.exists())


if __name__ == "__main__":
    unittest.main()
