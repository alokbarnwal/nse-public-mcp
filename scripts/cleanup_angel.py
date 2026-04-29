"""Remove all Angel-One backfill artifacts after a successful run.

Workflow:

1. Verify completeness — for each timeframe, count stocks at or above
   the per-timeframe threshold.  If any timeframe has fewer than 95% of
   the universe complete, abort with a warning so the operator can
   re-run / patch the backfill before cleaning up.

2. If verification passes (and ``--confirm`` was given), delete:

   * ``data/angel_fetcher.py``
   * ``data/angel_backfill.py``
   * ``config/angel_tokens.py``
   * ``scripts/fetch_angel_tokens.py``
   * ``logs/angel_unmapped.txt``
   * ``logs/angel_failed_*.txt``

   And remove ``smartapi-python`` and ``pyotp`` from ``requirements.txt``.

3. Verify cleanup — grep the source tree for any remaining ``angel`` /
   ``ANGEL_`` / ``smartapi`` / ``pyotp`` references in ``.py`` files.
   Anything left causes a non-zero exit so it's obvious there's still
   work to do.

4. Print a final state report.

Usage::

    python -m scripts.cleanup_angel             # dry run / verify only
    python -m scripts.cleanup_angel --confirm   # actually delete
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from config.settings import LOGS_DIR, ROOT
from db.connection import fetch_all, fetch_one


# daily=50 accommodates the long tail of recent IPOs whose total listed history
# is short — daily completeness is dominated by listing date, not backfill quality.
THRESHOLDS = {
    "daily": 50,
    "15min": 4500,
    "5min":  7000,
}

TIMEFRAME_TABLE = {
    "daily": "candles_daily",
    "15min": "candles_15min",
    "5min":  "candles_5min",
}

TIMEFRAME_TIME_COLUMN = {
    "daily": "candle_date",
    "15min": "candle_time",
    "5min":  "candle_time",
}

MIN_COMPLETENESS_PCT = 95.0

# Files to remove on cleanup.
PATHS_TO_DELETE = (
    ROOT / "data" / "angel_fetcher.py",
    ROOT / "data" / "angel_backfill.py",
    ROOT / "config" / "angel_tokens.py",
    ROOT / "scripts" / "fetch_angel_tokens.py",
    LOGS_DIR / "angel_unmapped.txt",
)
LOGS_GLOB_PATTERNS = (
    "angel_failed_*.txt",
)

REQUIREMENTS_PATH = ROOT / "requirements.txt"
PACKAGES_TO_REMOVE = ("smartapi-python", "pyotp")


# ---------------------------------------------------------------------------
# verification — completeness
# ---------------------------------------------------------------------------

def _universe_size() -> int:
    row = fetch_one("SELECT COUNT(*) AS n FROM stock_universe WHERE is_active = TRUE")
    return int(row["n"]) if row else 0


def _complete_count(timeframe: str, threshold: int) -> int:
    table = TIMEFRAME_TABLE[timeframe]
    rows = fetch_all(
        f"""SELECT COUNT(*) AS n FROM (
                SELECT symbol FROM `{table}`
                GROUP BY symbol
                HAVING COUNT(*) >= %s
            ) AS t""",
        (threshold,),
    )
    return int(rows[0]["n"]) if rows else 0


def _verify_completeness() -> tuple[bool, list[str]]:
    """Returns ``(ok, lines)``.  ``lines`` is the printable per-timeframe
    report regardless of pass/fail."""
    universe = _universe_size()
    if universe == 0:
        return False, ["stock_universe is empty — refusing to clean up"]

    lines: list[str] = []
    ok = True
    for tf, threshold in THRESHOLDS.items():
        n = _complete_count(tf, threshold)
        pct = (n / universe * 100.0) if universe else 0.0
        flag = "OK " if pct >= MIN_COMPLETENESS_PCT else "LOW"
        lines.append(f"  {flag}  {tf:<6}  complete={n}/{universe} ({pct:.1f}%) "
                     f"threshold={threshold}")
        if pct < MIN_COMPLETENESS_PCT:
            ok = False
    return ok, lines


# ---------------------------------------------------------------------------
# deletion
# ---------------------------------------------------------------------------

def _delete_files() -> list[str]:
    deleted: list[str] = []
    for p in PATHS_TO_DELETE:
        if p.exists():
            p.unlink()
            deleted.append(str(p.relative_to(ROOT)))
    for pattern in LOGS_GLOB_PATTERNS:
        for p in LOGS_DIR.glob(pattern):
            p.unlink()
            deleted.append(str(p.relative_to(ROOT)))
    return deleted


def _strip_requirements() -> list[str]:
    if not REQUIREMENTS_PATH.exists():
        return []
    text = REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()
    removed: list[str] = []
    kept: list[str] = []
    for line in text:
        stripped = line.strip().lower()
        # Drop full-line matches like "smartapi-python>=1.5"
        if any(stripped.startswith(p) for p in PACKAGES_TO_REMOVE):
            removed.append(line)
            continue
        kept.append(line)
    REQUIREMENTS_PATH.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
    return removed


# ---------------------------------------------------------------------------
# verification — leftover references
# ---------------------------------------------------------------------------

_LEFTOVER_PATTERNS = (
    re.compile(r"\bangel", re.IGNORECASE),
    re.compile(r"\bANGEL_"),
    re.compile(r"\bsmartapi\b", re.IGNORECASE),
    re.compile(r"\bpyotp\b", re.IGNORECASE),
)


def _scan_leftovers() -> list[tuple[Path, int, str]]:
    """Walks .py files under ROOT (skipping logs / venvs / caches)
    looking for leftover references.  Returns hits as ``(path, line, text)``.

    Hits inside ``scripts/cleanup_angel.py`` itself are skipped — this
    file legitimately mentions all of those names while it's still on disk.
    """
    skip_dirs = {".git", ".venv", "venv", "env", "__pycache__", "logs",
                 "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
    self_path = Path(__file__).resolve()
    hits: list[tuple[Path, int, str]] = []
    for path in ROOT.rglob("*.py"):
        if any(part in skip_dirs for part in path.parts):
            continue
        if path.resolve() == self_path:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if any(p.search(line) for p in _LEFTOVER_PATTERNS):
                hits.append((path.relative_to(ROOT), i, line.strip()))
    return hits


# ---------------------------------------------------------------------------
# final-state report
# ---------------------------------------------------------------------------

def _final_state_report() -> None:
    print("\n  Final state:")
    print("  Angel code removed")
    print("  Project is yfinance-only")

    counts = {}
    for tf in ("daily", "15min", "5min"):
        row = fetch_one(f"SELECT COUNT(*) AS n FROM `{TIMEFRAME_TABLE[tf]}`")
        counts[tf] = int(row["n"]) if row else 0
    print(f"  Total candles: daily={counts['daily']:,}  "
          f"15min={counts['15min']:,}  5min={counts['5min']:,}")
    print("  Ready for Week 2 (indicators)")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser(description="Cleanup Angel-One backfill artifacts")
    p.add_argument("--confirm", action="store_true",
                   help="Actually delete files; without this it's a dry run.")
    args = p.parse_args()

    print("=" * 60)
    print("  Angel cleanup — completeness verification")
    print("=" * 60)
    ok, lines = _verify_completeness()
    for line in lines:
        print(line)
    print("=" * 60)

    if not ok:
        print(f"\nABORT: at least one timeframe is below {MIN_COMPLETENESS_PCT:.0f}% "
              "completeness.  Re-run the backfill (or patch the failed "
              "stocks) before running cleanup.")
        return 1

    if not args.confirm:
        print("\nDRY RUN: completeness OK.  Re-run with --confirm to delete:")
        for path in PATHS_TO_DELETE:
            if path.exists():
                print(f"  rm {path.relative_to(ROOT)}")
        for pattern in LOGS_GLOB_PATTERNS:
            for hit in LOGS_DIR.glob(pattern):
                print(f"  rm {hit.relative_to(ROOT)}")
        print(f"  edit {REQUIREMENTS_PATH.relative_to(ROOT)} "
              f"(remove {', '.join(PACKAGES_TO_REMOVE)})")
        return 0

    deleted = _delete_files()
    removed_pkgs = _strip_requirements()
    print("\nDeleted files:")
    for d in deleted:
        print(f"  - {d}")
    if removed_pkgs:
        print("\nRemoved from requirements.txt:")
        for line in removed_pkgs:
            print(f"  - {line.strip()}")

    leftovers = _scan_leftovers()
    if leftovers:
        print("\nWARNING: leftover Angel references found:")
        for path, lineno, text in leftovers:
            print(f"  {path}:{lineno}: {text}")
        return 2

    print("\nNo leftover Angel/SmartAPI/pyotp references in source files.")
    _final_state_report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
