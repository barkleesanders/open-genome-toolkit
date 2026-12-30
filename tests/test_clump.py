"""Unit tests for scripts/clump.py (standard library unittest only).

All rows are synthetic: invented variant IDs, positions and p-values.

Run with:
    python3 -m unittest discover -s tests -p 'test_clump.py'
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "clump.py"

_spec = importlib.util.spec_from_file_location("clump", SCRIPT)
clump_mod = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["clump"] = clump_mod
_spec.loader.exec_module(clump_mod)

COLS = {"snp": "SNP", "chr": "CHR", "pos": "BP", "pval": "P"}
WINDOW = 500_000


def row(snp: str, chrom: str, pos: int, p: str) -> dict[str, str]:
    return {"SNP": snp, "CHR": chrom, "BP": str(pos), "P": p}


def run_clump(rows):
    stats = clump_mod.ClumpStats()
    kept = clump_mod.clump(rows, COLS, window_bp=WINDOW, stats=stats)
    return [r["SNP"] for r in kept], stats


class UnderflowingPValueTests(unittest.TestCase):
    def test_example_from_report_keeps_lead_and_far(self):
        kept, stats = run_clump([
            row("lead", "chr1", 1_000_000, "1e-400"),
            row("near", "chr1", 1_100_000, "1e-15"),
            row("far", "chr1", 5_000_000, "1e-9"),
        ])
        self.assertEqual(kept, ["lead", "far"])
        self.assertEqual(stats.unparseable, 0)
        self.assertEqual(stats.kept, 2)
        self.assertEqual(stats.removed, 1)

    def test_zero_is_valid_and_ranks_first(self):
        for zero in ("0", "0.0", "0e0", "0.000"):
            with self.subTest(zero=zero):
                kept, stats = run_clump([
                    row("weaker", "1", 1_000_000, "1e-300"),
                    row("zero", "1", 1_050_000, zero),
                ])
                self.assertEqual(kept, ["zero"])
                self.assertEqual(stats.unparseable, 0)

    def test_underflowing_values_ordered_by_written_size(self):
        # Both values are 0.0 as floats; the smaller written value must lead.
        for order in ((0, 1), (1, 0)):
            with self.subTest(order=order):
                candidates = [
                    row("p350", "1", 1_000_000, "1e-350"),
                    row("p400", "1", 1_200_000, "1e-400"),
                ]
                kept, stats = run_clump([candidates[i] for i in order])
                self.assertEqual(kept, ["p400"])
                self.assertEqual(stats.unparseable, 0)

    def test_zero_beats_underflowing_value(self):
        kept, _ = run_clump([
            row("tiny", "1", 1_000_000, "1e-400"),
            row("zero", "1", 1_100_000, "0"),
        ])
        self.assertEqual(kept, ["zero"])

    def test_full_ordering_across_independent_loci(self):
        # Far-apart loci are all kept; output order follows significance.
        kept, stats = run_clump([
            row("e300", "1", 10_000_000, "1e-300"),
            row("e9", "1", 20_000_000, "1e-9"),
            row("e400", "1", 30_000_000, "1E-400"),
            row("zero", "1", 40_000_000, "0"),
            row("e350", "1", 50_000_000, "2.5e-350"),
            row("one", "1", 60_000_000, "1"),
        ])
        self.assertEqual(kept, ["zero", "e400", "e350", "e300", "e9", "one"])
        self.assertEqual(stats.unparseable, 0)

    def test_numeric_float_values_still_accepted(self):
        rows = [
            {"SNP": "a", "CHR": "1", "BP": "1000000", "P": 1e-20},
            {"SNP": "b", "CHR": "1", "BP": "1100000", "P": 0.0},
        ]
        kept, stats = run_clump(rows)
        self.assertEqual(kept, ["b"])
        self.assertEqual(stats.unparseable, 0)


class InvalidPValueTests(unittest.TestCase):
    INVALID = ("-1e-5", "-1", "1.5", "2", "1.0000001", "nan", "NaN", "-nan",
               "inf", "-inf", "Infinity", "abc", "", "  ", "1e-5x", "NA")

    def test_invalid_values_are_unparseable(self):
        for bad in self.INVALID:
            with self.subTest(value=bad):
                kept, stats = run_clump([
                    row("bad", "1", 1_000_000, bad),
                    row("ok", "1", 9_000_000, "1e-8"),
                ])
                self.assertEqual(kept, ["ok"])
                self.assertEqual(stats.unparseable, 1)

    def test_parse_pval_boundaries(self):
        parse = clump_mod.parse_pval
        self.assertIsNotNone(parse("0"))
        self.assertIsNotNone(parse("1"))
        self.assertIsNotNone(parse(" 1e-400 "))
        self.assertLess(parse("1e-400"), parse("1e-350"))
        self.assertLess(parse("0"), parse("1e-400"))
        self.assertIsNone(parse(None))
        for bad in self.INVALID:
            with self.subTest(value=bad):
                self.assertIsNone(parse(bad))


class CommandLineTests(unittest.TestCase):
    def _run(self, text: str, *extra: str) -> tuple[str, list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "gwas_in.txt"
            out = Path(tmp) / "gwas_out.txt"
            inp.write_text(text, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(inp),
                 "--output", str(out), *extra],
                capture_output=True, text=True, check=True,
            )
            lines = out.read_text(encoding="utf-8").splitlines()
            ids = [line.split("\t")[0] for line in lines[1:]]
            return proc.stdout, ids

    EXAMPLE = (
        "SNP\tCHR\tBP\tP\n"
        "lead\tchr1\t1000000\t1e-400\n"
        "near\tchr1\t1100000\t1e-15\n"
        "far\tchr1\t5000000\t1e-9\n"
    )

    def test_cli_example(self):
        stdout, ids = self._run(self.EXAMPLE)
        self.assertEqual(ids, ["lead", "far"])
        self.assertIn("0 unparseable", stdout)

    def test_cli_output_keeps_written_p_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "gwas_in.txt"
            out = Path(tmp) / "gwas_out.txt"
            inp.write_text(self.EXAMPLE, encoding="utf-8")
            subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(inp), "--output", str(out)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("lead\tchr1\t1000000\t1e-400", out.read_text(encoding="utf-8"))

    def test_p_threshold_keeps_zero_and_underflowing_hits(self):
        text = self.EXAMPLE + "zero\tchr2\t1000000\t0\nweak\tchr3\t1000000\t0.01\n"
        stdout, ids = self._run(text, "--p-threshold", "5e-8")
        self.assertEqual(ids, ["zero", "lead", "far"])
        self.assertIn("0 unparseable", stdout)

    def test_p_threshold_compares_exactly_below_float_range(self):
        text = (
            "SNP\tCHR\tBP\tP\n"
            "a\t1\t1000000\t1e-400\n"
            "b\t2\t1000000\t1e-360\n"
            "c\t3\t1000000\t0\n"
        )
        _, ids = self._run(text, "--p-threshold", "1e-380")
        self.assertEqual(ids, ["c", "a"])

    def test_p_threshold_counts_invalid_values_as_unparseable(self):
        text = (
            "SNP\tCHR\tBP\tP\n"
            "ok\t1\t1000000\t1e-12\n"
            "neg\t2\t1000000\t-1e-9\n"
            "big\t3\t1000000\t1.5\n"
            "nan\t4\t1000000\tnan\n"
            "txt\t5\t1000000\tabc\n"
        )
        stdout, ids = self._run(text, "--p-threshold", "5e-8")
        self.assertEqual(ids, ["ok"])
        self.assertIn("4 unparseable", stdout)

    def test_self_test_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--self-test"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
