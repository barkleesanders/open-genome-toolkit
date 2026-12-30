#!/usr/bin/env bash
# Tests for scripts/prepare_for_imputation.sh that need no real genomics tools.
# Small stub plink2, bcftools and bgzip programs are put first on PATH; they
# record what they were asked to read and write empty placeholder outputs.
# All input files are synthetic: no human's data is used here.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/prepare_for_imputation.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

failures=0
pass() { printf '  \033[32mok\033[0m   %s\n' "$1"; }
fail() { printf '  \033[31mFAIL\033[0m %s\n' "$1"; failures=$((failures + 1)); }

# --- stub tools -------------------------------------------------------------
STUBS="$TMP/stubs"
mkdir -p "$STUBS"

cat > "$STUBS/plink2" <<'EOF'
#!/usr/bin/env bash
# Stub plink2: fails like the real one when --23file names a missing file,
# writes empty .bed/.bim/.fam for --make-bed, and a placeholder VCF for
# --recode on chromosome 1 only (other chromosomes have "no variants").
in23="" out="" chr="" recode=0
while [ $# -gt 0 ]; do
  case "$1" in
    --23file) in23="$2"; shift ;;
    --out) out="$2"; shift ;;
    --chr) chr="$2"; shift ;;
    --recode) recode=1 ;;
  esac
  shift
done
if [ -n "$in23" ]; then
  printf '%s\n' "$in23" >> "$STUB_LOG"
  [ -f "$in23" ] || { echo "stub plink2: cannot open $in23" >&2; exit 2; }
fi
if [ "$recode" -eq 1 ]; then
  [ "$chr" = "1" ] || exit 3
  printf 'stub vcf\n' > "$out.vcf.gz"
else
  : > "$out.bed"; : > "$out.bim"; : > "$out.fam"
fi
EOF

cat > "$STUBS/bcftools" <<'EOF'
#!/usr/bin/env bash
# Stub bcftools: "sort IN -Oz -o OUT" copies, "index -f F" writes F.csi.
case "$1" in
  sort) in="$2" out=""
        while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
        cp "$in" "$out" ;;
  index) touch "${!#}.csi" ;;
  *) exit 1 ;;
esac
EOF

printf '#!/usr/bin/env bash\nexit 0\n' > "$STUBS/bgzip"
chmod +x "$STUBS/plink2" "$STUBS/bcftools" "$STUBS/bgzip"

# --- helpers ----------------------------------------------------------------
# write_export FILE HEADER_LINE: a synthetic 23andMe-layout export.
write_export() {
  { [ -n "$2" ] && printf '%s\n' "$2"
    printf '# This synthetic file was written by the test suite.\n'
    printf 'rsid\tchromosome\tposition\tgenotype\n'
    printf 'rs0000001\t1\t1000\tAA\n'
    printf 'rs0000002\t1\t2000\tCT\n'
  } > "$1"
}

# run_case DIR ARGS...: run the script from DIR with the stubs on PATH.
# Sets RC and OUT (stdout and stderr, colour codes removed).
run_case() {
  local dir="$1"; shift
  export STUB_LOG="$dir/plink2.log"
  : > "$STUB_LOG"
  set +e
  OUT=$(cd "$dir" && PATH="$STUBS:$PATH" bash "$SCRIPT" "$@" 2>&1)
  RC=$?
  set -e
  OUT=$(printf '%s' "$OUT" | sed $'s/\033\\[[0-9;]*m//g')
}

new_case() { local d="$TMP/case$1"; mkdir -p "$d"; printf '%s' "$d"; }

declared() { grep -o 'reference build declared by your file: [A-Za-z0-9]*' <<<"$OUT" | awk '{print $NF}'; }

# --- build detection --------------------------------------------------------
echo "== build detection =="
i=0
check_build() {
  local header="$1" want="$2" d got
  i=$((i + 1)); d=$(new_case "b$i")
  write_export "$d/raw_export.txt" "$header"
  run_case "$d" raw_export.txt out/
  got=$(declared)
  if [ "$got" = "$want" ] && [ "$RC" -eq 0 ]; then
    pass "'$header' -> $want"
  else
    fail "'$header' -> expected $want (exit 0), got '${got}' (exit $RC)"
  fi
}

check_build '# More information on reference human assembly build 37 (a.k.a. Annotation Release 104):' GRCh37
check_build '#Genotypes were called relative to the human reference build 37.1' GRCh37
check_build '# Reference: GRCh37' GRCh37
check_build '# Coordinates are on hg19' GRCh37
check_build '# reference human assembly build 38' GRCh38
check_build '# Reference: GRCh38' GRCh38
check_build '# Coordinates are on hg38' GRCh38
check_build '# No build is stated in this header' UNKNOWN
check_build '# build 37 positions lifted to GRCh38' UNKNOWN
check_build '# reference human assembly build 370' UNKNOWN

check_unsupported() {
  local header="$1" d
  i=$((i + 1)); d=$(new_case "b$i")
  write_export "$d/raw_export.txt" "$header"
  run_case "$d" raw_export.txt out/
  if [ "$RC" -ne 0 ] && grep -qi 'not supported' <<<"$OUT" \
     && ! grep -q 'GRCh37$\|GRCh38$' <<<"$(declared)" \
     && [ ! -e "$d/out/chr1.vcf.gz" ]; then
    pass "'$header' -> reported unsupported, no VCFs written"
  else
    fail "'$header' -> expected an unsupported-build error, got declared '$(declared)' (exit $RC)"
  fi
}

check_unsupported '# reference human assembly build 36'
check_unsupported '# Coordinates are on hg18'

# --- input path resolution --------------------------------------------------
echo
echo "== input path is resolved before changing into the output directory =="
check_paths() {
  local label="$1" raw="$2" outdir="$3" d want
  i=$((i + 1)); d=$(new_case "p$i")
  mkdir -p "$d/$(dirname "$raw")"
  write_export "$d/$raw" '# reference human assembly build 37'
  want="$(cd "$d/$(dirname "$raw")" && pwd)/$(basename "$raw")"
  run_case "$d" "$raw" "$outdir"
  if [ "$RC" -eq 0 ] && [ "$(head -n 1 "$STUB_LOG")" = "$want" ] \
     && [ -e "$d/$outdir/chr1.vcf.gz" ] && [ -e "$d/$outdir/chr1.vcf.gz.csi" ]; then
    pass "$label"
  else
    fail "$label: exit $RC, plink2 was given '$(head -n 1 "$STUB_LOG")', expected '$want'"
    printf '%s\n' "$OUT" | sed 's/^/        /'
  fi
}

check_paths "documented call: raw_export.txt output_dir/" raw_export.txt output_dir/
check_paths "nested output directory: raw_export.txt a/b/out" raw_export.txt a/b/out
check_paths "input in a subdirectory: data/raw.txt out/" data/raw.txt out/

i=$((i + 1)); d=$(new_case "p$i")
write_export "$d/raw_export.txt" '# reference human assembly build 37'
run_case "$d" "$d/raw_export.txt" "$d/out"
if [ "$RC" -eq 0 ] && [ "$(head -n 1 "$STUB_LOG")" = "$d/raw_export.txt" ]; then
  pass "absolute input and output paths still work"
else
  fail "absolute paths: exit $RC, plink2 was given '$(head -n 1 "$STUB_LOG")'"
fi

# --- prerequisites ----------------------------------------------------------
echo
echo "== prerequisite check =="
d=$(new_case pre)
run_case "$d" --check
if [ "$RC" -eq 0 ] && grep -q 'All prerequisites present' <<<"$OUT"; then
  pass "--check passes with plink2, bcftools and bgzip on PATH"
else
  fail "--check with stubs: exit $RC"
fi

echo
if [ "$failures" -eq 0 ]; then
  printf '\033[32mAll prepare_for_imputation.sh checks passed.\033[0m\n'
else
  printf '\033[31m%d check(s) failed.\033[0m\n' "$failures"
  exit 1
fi
