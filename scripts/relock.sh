#!/usr/bin/env bash
# Regenerate the hash-pinned lock files after changing dependencies in
# pyproject.toml or requirements/build-tools.in.
#
# Why this script exists: Renovate bumps the version bounds in pyproject.toml
# but does not regenerate these files, so the locks drift from the bounds. In
# 2026-09 the lock pinned PySide6 6.11.0 while pyproject.toml required
# >=6.11.2. tests/test_lock_consistency.py fails when that happens again.
#
# Rules this script enforces:
#   - --universal: resolve platform and Python-version markers for every
#     target. A lock compiled on Linux otherwise drops Windows-only packages
#     (colorama for pytest), and a lock compiled on 3.14 drops packages only
#     older Pythons need. Either one makes
#     `pip install --require-hashes` fail on the affected CI runner.
#   - --python-version 3.11: the requires-python floor.
#   - --exclude-newer: the 14-day supply-chain cooldown, applied to every
#     package including transitive ones (Renovate's minimumReleaseAge only
#     covers the direct dependencies it bumps).
#   - Security fixes do not wait for the cooldown. Every package in
#     security_fixes is upgraded (uv otherwise keeps the pins already in the
#     output file). An entry with "=cutoff" also lets that package through
#     up to a cutoff just after its patched release, and no further, so newer
#     unreviewed releases of the same package still wait. Remove an entry
#     once the locks hold the fix and the global cutoff has passed its date.
#   - Order: lock.txt first, then the files constrained by it.
#   - ci-tools.txt is not constrained by lock.txt and targets Python 3.11,
#     which every CI tooling job uses (see requirements/ci-tools.in).
#
# Usage: scripts/relock.sh            (cutoff = 14 days ago)
#        scripts/relock.sh 2026-09-30 (explicit cutoff date, UTC)
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ $# -ge 1 ]]; then
  cutoff="$1T00:00:00Z"
else
  cutoff="$(date -u -d '14 days ago' +%Y-%m-%dT00:00:00Z)"
fi

# "package" (fix already past the cooldown) or "package=cutoff" (cutoff
# just after the patched release's PyPI upload time).
security_fixes=(
  # The certifi, filelock and setuptools cutoffs of 2026-10 were removed on
  # 2026-12-15: the global cutoff passed them, and the filelock cap held
  # filelock at 4.2.1 while 4.3.0 fixes 31 advisories (CI tools only).
  # filelock 4.3.0: GHSA-jcf5-mpj4-xfg8, GHSA-fmp2-7mgr-gp5h and 29 more
  # (CI tools only). Released 2026-11-22, inside the global cooldown.
  filelock
  # yt-dlp-ejs 0.9.0 (2026-12-05) is not a security fix: it pairs with the
  # yt-dlp 2026.12.12 engine, whose built-in solver is 0.9.0. The operator
  # took that engine before its cooldown (2026-12-15). Remove this entry
  # once the global cutoff passes 2026-12-06.
  yt-dlp-ejs=2026-12-06T00:00:00Z
  # urllib3 2.8.0: GHSA-vxq7-64xx-v4gw, GHSA-8988-9cw3-xx77 and 1 more.
  urllib3
  # msgpack 1.2.3: GHSA-j586-36cw-2gc2 (CI tools only).
  msgpack
  # black 26.10.1: GHSA-cg8m-r9f2-5wm2 (CI tools only).
  black
)
exceptions=()
for fix in "${security_fixes[@]}"; do
  exceptions+=(--upgrade-package "${fix%%=*}")
  if [[ $fix == *=* ]]; then
    exceptions+=(--exclude-newer-package "$fix")
  fi
done

base=(--universal --generate-hashes --exclude-newer "$cutoff" "${exceptions[@]}" --quiet)
common=("${base[@]}" --python-version 3.11)

echo "Cooldown cutoff: $cutoff (security exceptions: ${security_fixes[*]})"
uv pip compile pyproject.toml "${common[@]}" -o requirements/lock.txt
uv pip compile requirements/build-tools.in -c requirements/lock.txt "${common[@]}" -o requirements/build-tools.txt
uv pip compile pyproject.toml --extra dev -c requirements/lock.txt "${common[@]}" -o requirements/dev.txt
# pip itself, hash-pinned and constrained to the version dev.txt uses, so CI
# can upgrade pip with --require-hashes (Scorecard PinnedDependencies).
uv pip compile requirements/pip.in -c requirements/dev.txt "${common[@]}" -o requirements/pip.txt
uv pip compile requirements/ci-tools.in "${base[@]}" --python-version 3.11 -o requirements/ci-tools.txt

echo "Regenerated requirements/lock.txt, build-tools.txt, dev.txt, pip.txt and ci-tools.txt."
echo "Next: run the test suite, then commit the five files together."
