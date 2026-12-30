#!/usr/bin/env python3
"""Unit tests for scripts/score_pgs.py (standard library only).

Every genotype here is synthetic. The rsIDs are placeholders that do not exist
in dbSNP, and no call in this file comes from a real person.

Run from the repository root:
    python3 -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import importlib.util
import io
import sys
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "score_pgs.py"
_spec = importlib.util.spec_from_file_location("score_pgs", _SCRIPT)
score_pgs = importlib.util.module_from_spec(_spec)
sys.modules["score_pgs"] = score_pgs  # dataclasses look the module up by name
_spec.loader.exec_module(score_pgs)

HEADER_WITH_OTHER = "rsid\teffect_allele\tother_allele\teffect_weight\n"
HEADER_NO_OTHER = "rsid\teffect_allele\teffect_weight\n"


def rows_from(text: str) -> list[dict[str, str]]:
    rows, _ = score_pgs.parse_scoring_file(io.StringIO(text))
    return rows


def one_variant(effect: str, other: str | None, weight: str = "0.5"):
    if other is None:
        return rows_from(HEADER_NO_OTHER + f"rs0000001\t{effect}\t{weight}\n")
    return rows_from(HEADER_WITH_OTHER + f"rs0000001\t{effect}\t{other}\t{weight}\n")


def run(call: str, effect: str, other: str | None, weight: str = "0.5"):
    return score_pgs.score({"rs0000001": call}, one_variant(effect, other, weight))


class AlleleMismatchTests(unittest.TestCase):
    """Calls whose bases do not fit the scoring file's pair are not scored."""

    def assert_mismatch(self, res) -> None:
        self.assertEqual(res.variants_allele_mismatch, 1)
        self.assertEqual(res.variants_matched, 0)
        self.assertEqual(res.effect_alleles_counted, 0)
        self.assertEqual(res.raw_score, 0.0)

    def test_reported_case_ag_against_a_c(self):
        res = run("AG", "A", "C")
        self.assert_mismatch(res)
        self.assertIn("raw score (sum of weighted dosages) : 0.000000", res.report())
        self.assertIn("skipped, alleles disagree           : 1", res.report())

    def test_reversed_order_ga_against_a_c(self):
        self.assert_mismatch(run("GA", "A", "C"))

    def test_effect_allele_mixed_with_opposite_strand_base(self):
        # A fits the A/G pair on this strand, C fits it only on the other.
        self.assert_mismatch(run("AC", "A", "G"))

    def test_flipped_effect_allele_mixed_with_same_strand_base(self):
        # T is the flipped A, G is the unflipped G: the strands disagree.
        self.assert_mismatch(run("TG", "A", "G"))
        self.assertEqual(run("TG", "A", "G").variants_strand_flipped, 0)

    def test_third_allele_with_other_allele(self):
        self.assert_mismatch(run("CG", "A", "C"))

    def test_mismatch_adds_nothing_to_other_variants(self):
        rows = rows_from(
            HEADER_WITH_OTHER
            + "rs0000001\tA\tG\t0.10\n"
            + "rs0000002\tA\tC\t0.50\n"
        )
        res = score_pgs.score({"rs0000001": "AA", "rs0000002": "AG"}, rows)
        self.assertAlmostEqual(res.raw_score, 0.20)
        self.assertEqual(res.variants_matched, 1)
        self.assertEqual(res.variants_allele_mismatch, 1)
        self.assertEqual(res.effect_alleles_counted, 2)


class CorrectCallTests(unittest.TestCase):
    """Calls that fit the pair score exactly as before the change."""

    def check(self, call, effect, other, dosage, flipped):
        res = run(call, effect, other)
        self.assertEqual(res.variants_matched, 1, call)
        self.assertEqual(res.variants_allele_mismatch, 0, call)
        self.assertEqual(res.effect_alleles_counted, dosage, call)
        self.assertAlmostEqual(res.raw_score, 0.5 * dosage)
        self.assertEqual(res.variants_strand_flipped, flipped, call)

    def test_same_strand(self):
        self.check("AA", "A", "G", 2, 0)
        self.check("AG", "A", "G", 1, 0)
        self.check("GA", "A", "G", 1, 0)
        self.check("GG", "A", "G", 0, 0)

    def test_opposite_strand(self):
        self.check("TT", "A", "G", 2, 1)
        self.check("TC", "A", "G", 1, 1)
        self.check("CT", "A", "G", 1, 1)
        # Homozygous for the flipped other allele: a real zero dosage, and as
        # before it is not counted as a strand flip.
        self.check("CC", "A", "G", 0, 0)

    def test_single_base_calls(self):
        self.check("A", "A", "G", 1, 0)
        self.check("G", "A", "G", 0, 0)
        self.check("T", "A", "G", 1, 1)

    def test_lowercase_alleles_in_scoring_file(self):
        self.check("AG", "a", "g", 1, 0)


class PalindromeTests(unittest.TestCase):
    def test_a_t_and_c_g_still_skipped(self):
        for effect, other, call in (
            ("A", "T", "AT"), ("T", "A", "TT"),
            ("C", "G", "CG"), ("G", "C", "GG"),
            ("A", "T", "AG"),  # skipped before the allele check, as before
        ):
            res = run(call, effect, other)
            self.assertEqual(res.variants_ambiguous_skipped, 1, (effect, other, call))
            self.assertEqual(res.variants_matched, 0)
            self.assertEqual(res.variants_allele_mismatch, 0)
            self.assertEqual(res.raw_score, 0.0)


class NoOtherAlleleTests(unittest.TestCase):
    """Without other_allele the old effect-allele-only behaviour is kept."""

    def test_counts_effect_allele_without_checking_partner(self):
        res = run("AG", "A", None)
        self.assertEqual(res.variants_matched, 1)
        self.assertEqual(res.variants_allele_mismatch, 0)
        self.assertAlmostEqual(res.raw_score, 0.5)
        self.assertTrue(any("no other_allele column" in w for w in res.warnings))

    def test_flip_and_mismatch_without_other_allele(self):
        flipped = run("TC", "A", None)
        self.assertEqual(flipped.variants_strand_flipped, 1)
        self.assertAlmostEqual(flipped.raw_score, 0.5)
        neither = run("GG", "A", None)
        self.assertEqual(neither.variants_allele_mismatch, 1)
        self.assertEqual(neither.variants_matched, 0)

    def test_blank_other_allele_cell_behaves_like_missing_column(self):
        rows = rows_from(HEADER_WITH_OTHER + "rs0000001\tA\t\t0.5\n")
        res = score_pgs.score({"rs0000001": "AG"}, rows)
        self.assertEqual(res.variants_matched, 1)
        self.assertAlmostEqual(res.raw_score, 0.5)


class RegressionTests(unittest.TestCase):
    def test_builtin_self_test_passes(self):
        out = io.StringIO()
        old = sys.stdout
        sys.stdout = out
        try:
            self.assertEqual(score_pgs.self_test(), 0)
        finally:
            sys.stdout = old

    def test_sample_file_total_unchanged(self):
        rows = rows_from(score_pgs.SAMPLE_SCORE_FILE)
        genome = {
            "rs0000001": "AA",
            "rs0000002": "CT",
            "rs0000003": "GC",
            "rs0000004": "TA",
        }
        res = score_pgs.score(genome, rows)
        self.assertAlmostEqual(res.raw_score, 0.40)
        self.assertEqual(res.variants_matched, 2)
        self.assertEqual(res.variants_ambiguous_skipped, 2)
        self.assertEqual(res.variants_missing, 1)
        self.assertEqual(res.variants_allele_mismatch, 0)


if __name__ == "__main__":
    unittest.main()
