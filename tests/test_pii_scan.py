"""Unit tests for scripts/pii_scan.py (standard library unittest only).

Every fixture is synthetic and built at run time in a temporary directory, so
this file holds no genotype row, SSN or other pattern the scanner looks for.
The rsIDs are public identifiers; the genotype calls next to them are invented.

Run with:
    python3 -m unittest discover -s tests -p 'test_pii_scan.py'
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "pii_scan.py"

_spec = importlib.util.spec_from_file_location("pii_scan", SCRIPT)
pii_scan = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["pii_scan"] = pii_scan
_spec.loader.exec_module(pii_scan)

# Pieces are joined at run time so the scanner never sees them in this file.
RSID = "rs" + "4477212"
SSN = "123" + "-45-" + "6789"


def row(sep: str, *fields: str, quote: str = "") -> str:
    return sep.join(f"{quote}{f}{quote}" for f in fields)


def genotype_hits(line: str) -> bool:
    rule = next(r for r in pii_scan.RULES if r.name == "genotype_row")
    return rule.pattern.search(line) is not None


def run_scan(*paths: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, paths)],
        capture_output=True, text=True, check=False,
    )


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path


class EncodingTests(TempDirCase):
    def test_latin1_file_with_ssn_is_a_scanner_error_naming_the_file(self) -> None:
        path = self.write("notes.txt", f"Caf\xe9 visit, SSN {SSN}\n".encode("latin-1"))
        result = run_scan(path)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("notes.txt", result.stderr)
        self.assertNotIn("PASS", result.stdout)

    def test_undecodable_file_found_in_a_directory_walk_fails_the_scan(self) -> None:
        self.write("clean.md", b"Nothing to see here.\n")
        self.write("export.dat", b"not text \x81\x82\xfd\n" * 3)
        result = run_scan(self.dir)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("export.dat", result.stderr)

    def test_binary_with_nul_bytes_that_is_not_utf16_fails(self) -> None:
        path = self.write("blob.bin", bytes(range(256)) * 4)
        result = run_scan(path)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("blob.bin", result.stderr)

    def test_undecodable_file_with_a_skipped_suffix_is_not_an_error(self) -> None:
        path = self.write("chart.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xd8")
        self.assertIn(".png", pii_scan.SKIP_SUFFIXES)
        result = run_scan(path)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_utf16_dna_export_with_bom_is_decoded_and_flagged(self) -> None:
        text = "# synthetic export\n" + row("\t", RSID, "1", "82154", "AA") + "\n"
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                data = text.encode(encoding)
                if encoding != "utf-16":  # add the BOM the bare codecs omit
                    data = "\ufeff".encode(encoding) + data
                path = self.write(f"export-{encoding}.txt", data)
                result = run_scan(path)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("[genotype_row]", result.stdout)

    def test_utf16_without_bom_is_decoded_and_flagged(self) -> None:
        text = "rsid\tchromosome\tposition\tgenotype\n" + row("\t", RSID, "1", "82154", "AA") + "\n"
        for encoding in ("utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                path = self.write(f"nobom-{encoding}.txt", text.encode(encoding))
                result = run_scan(path)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("[genotype_row]", result.stdout)

    def test_utf16_text_with_ssn_is_flagged(self) -> None:
        path = self.write("letter.txt", f"Applicant SSN {SSN}\n".encode("utf-16"))
        result = run_scan(path)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("[ssn]", result.stdout)

    def test_utf8_with_bom_and_utf32_are_scanned(self) -> None:
        text = f"SSN {SSN}\n"
        for name, data in (
            ("bom8.txt", b"\xef\xbb\xbf" + text.encode("utf-8")),
            ("wide32.txt", text.encode("utf-32")),
        ):
            with self.subTest(name=name):
                result = run_scan(self.write(name, data))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("[ssn]", result.stdout)

    def test_decode_text_raises_on_bad_utf16_after_bom(self) -> None:
        with self.assertRaises(pii_scan.UndecodableFile):
            pii_scan.decode_text(b"\xff\xfe" + b"\x00\xd8")  # lone high surrogate

    def test_plain_utf8_still_decodes(self) -> None:
        self.assertEqual(pii_scan.decode_text("na\u00efve\n".encode("utf-8")), "na\u00efve\n")


class GenotypeRowTests(TempDirCase):
    def test_tab_separated_raw_export_is_flagged(self) -> None:
        text = "rsid\tchromosome\tposition\tgenotype\n" + row("\t", RSID, "1", "82154", "AA") + "\n"
        result = run_scan(self.write("raw.txt", text.encode("utf-8")))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("raw.txt:2: [genotype_row]", result.stdout)

    def test_row_shapes_that_must_match(self) -> None:
        cases = {
            "tab, one genotype column": row("\t", RSID, "1", "82154", "AA"),
            "tab, two allele columns": row("\t", RSID, "1", "82154", "A", "G"),
            "comma": row(",", RSID, "1", "82154", "CT"),
            "comma with spaces": row(", ", RSID, "1", "82154", "CT"),
            "double-quoted comma": row(",", RSID, "1", "82154", "AG", quote='"'),
            "double-quoted two alleles": row(",", RSID, "1", "82154", "A", "G", quote='"'),
            "single-quoted tab": row("\t", RSID, "1", "82154", "GG", quote="'"),
            "lower-case call": row("\t", RSID, "1", "82154", "ag"),
            "no-call": row("\t", RSID, "1", "82154", "--"),
            "haploid X call": row("\t", RSID, "X", "2700157", "T"),
            "chr prefix": row("\t", RSID, "chr1", "82154", "AA"),
            "mitochondrial": row("\t", RSID, "MT", "152", "C"),
            "indel call": row("\t", RSID, "1", "82154", "DI"),
            "trailing CR": row("\t", RSID, "1", "82154", "AA") + "\r",
            "leading spaces": "  " + row("\t", RSID, "1", "82154", "AA"),
        }
        for label, line in cases.items():
            with self.subTest(label=label):
                self.assertTrue(genotype_hits(line), repr(line))

    def test_benign_lines_that_must_not_match(self) -> None:
        cases = {
            "PGS scoring row has a weight after the alleles":
                row("\t", RSID, "1", "82154", "A", "G", "0.1032"),
            "rsID cited in prose": f"See dbSNP for {RSID} on chromosome 1.",
            "header row": row("\t", "rsid", "chromosome", "position", "genotype"),
            "leading-zero placeholder ID used by synthetic tests":
                row("\t", "rs" + "0000001", "1", "1000", "AA"),
            "missing position": row("\t", RSID, "1", "AA"),
            "non-allele call": row("\t", RSID, "1", "82154", "NN"),
        }
        for label, line in cases.items():
            with self.subTest(label=label):
                self.assertFalse(genotype_hits(line), repr(line))

    def test_allow_comment_still_excuses_a_synthetic_row(self) -> None:
        line = row("\t", RSID, "1", "82154", "AA") + "  # pii-scan:allow"
        result = run_scan(self.write("fixture.txt", (line + "\n").encode("utf-8")))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class RepositoryTests(unittest.TestCase):
    def test_self_test_passes(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--self-test"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_repository_scans_clean(self) -> None:
        result = run_scan()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
