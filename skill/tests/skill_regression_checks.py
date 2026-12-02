#!/usr/bin/env python3
"""Regression checks for the bsrn-event-analysis Claude skill (skill/bsrn-event-analysis).

Run before proposing or merging any change to the skill:

    python skill/tests/skill_regression_checks.py            # offline checks (seconds)
    python skill/tests/skill_regression_checks.py --online   # plus PANGAEA station-month checks (minutes)

Offline:
  1. vendored .dat parser identical to tools/qc-graphs/bsrn_qc.py
  2. QC port flags identical to the dashboard's run_qc_checks on input/tat0426.dat
  3. CSV exports of several months are stacked, record types merged, missing columns tolerated

Online (fetches published months from PANGAEA, no data stored in the repo):
  4. five station-months from the event log WITHOUT tracker problems must not produce
     tracker 'confirmed'/'probable' days or any 'remove' action
  5. known clear-sky closure steps must be found (RUN 2025 post-cyclone, GOB 10 Aug 2026)
  6. positive tracker case SEL 2026-07 (PANGAEA.998422, version of 2026-12-02): whole tracker off the sun on
     clear mornings, capture at ~30 deg elevation; these days must come out 'confirmed'.
     The original version is kept as a LOCAL fixture (not in git, BSRN-1.0 licence):
     skill/tests/fixtures/SEL_2026-07_PANGAEA_998422.tab.gz, verified by SHA-256. Without the fixture the test
     downloads from PANGAEA and uses the download only if the checksum still matches; a reprocessed version
     (off-sun minutes removed) is skipped with a message instead of failing.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_SCRIPTS = PROJECT_ROOT / "skill" / "bsrn-event-analysis" / "scripts"
UPSTREAM_QC = PROJECT_ROOT / "tools" / "qc-graphs" / "bsrn_qc.py"
VENDORED = SKILL_SCRIPTS / "vendor" / "bsrn_dat_parser.py"
FIXTURE = PROJECT_ROOT / "input" / "tat0426.dat"

# station, start, end (exclusive), expected closure steps: (series, between, sign) that must be present,
# expected 'confirmed' tracker days (exact set; empty = clean month, no confirmed/probable/remove allowed)
SEL_CONFIRMED = ["2026-07-23", "2026-07-24", "2026-07-26", "2026-07-29", "2026-07-31"]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
# original versions of datasets that hold known cases: case code -> (DOI, local file, SHA-256 of the .tab text)
PINNED = {
    "SEL": ("10.1594/PANGAEA.998422", "SEL_2026-07_PANGAEA_998422.tab.gz",
            "f8ea9560b457ee3a3233baedea91d3934ed8369e7cb76e264e20fcff8fc234ac"),
}
ONLINE_CASES = [
    ("GOB", "2026-08-01", "2026-09-01", [("PM", "2026-08-09 / 2026-08-10", +1)], []),  # GOB_20260813_event.md
    ("GIM", "2026-07-01", "2026-08-01", [], []),  # smoke; dataset without sd columns (used to crash)
    ("PAR", "2026-08-01", "2026-09-01", [], []),  # convective showers
    ("IZA", "2026-08-01", "2026-09-01", [], []),  # eclipse, dust
    ("RUN", "2025-02-15", "2025-03-15", [("AM", "2025-02-21 / 2025-03-02", +1),   # post-cyclone DIR deficit
                                          ("AM", "2025-03-05 / 2025-03-06", -1)], []),  # realignment/cleaning 6 Mar
    ("SEL", "2026-07-01", "2026-08-01", [], SEL_CONFIRMED),  # positive case: tracker off the sun
]


def load_module(name: str, path: Path):
    if not path.is_file():
        raise FileNotFoundError(f"Missing {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _top_level(path: Path) -> dict[str, str]:
    out = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = ast.dump(node.value)
    return out


def test_vendored_parser_in_sync() -> None:
    vendored, upstream = _top_level(VENDORED), _top_level(UPSTREAM_QC)
    assert vendored, "vendored parser defines nothing"
    for name, dump in vendored.items():
        assert name in upstream, f"{name} vendored but missing in {UPSTREAM_QC.name}"
        assert upstream[name] == dump, (
            f"{name} differs from {UPSTREAM_QC.name}: copy the upstream definition into {VENDORED.name}")


def test_qc_port_matches_dashboard() -> None:
    os.environ.setdefault("MPLBACKEND", "Agg")
    upstream = load_module("bsrn_qc_upstream", UPSTREAM_QC)
    sys.path.insert(0, str(SKILL_SCRIPTS))
    import bsrn_qc_port as port  # noqa: E402

    df, meta = upstream.parse_dat_file(str(FIXTURE))
    lat, lon = meta["latitude"], meta["longitude"]
    a = upstream.run_qc_checks(upstream.compute_solar_auxiliary(df.copy(), lat, lon))
    b = port.run_qc(port.solar_auxiliary(df.copy(), lat, lon))
    assert float((a.SZA - b.SZA).abs().max()) == 0.0, "solar zenith angle differs from dashboard"
    qc_cols = sorted(c for c in a.columns if c.endswith("Qc"))
    assert qc_cols, "no QC columns from dashboard"
    for col in qc_cols:
        assert col in b, f"{col} missing in skill QC port"
        x, y = a[col].fillna(-1).astype(int), b[col].fillna(-1).astype(int)
        n = int((x != y).sum())
        assert n == 0, f"{col}: {n} minutes with different flags than run_qc_checks"


def test_csv_export_merge() -> None:
    sys.path.insert(0, str(SKILL_SCRIPTS))
    import bsrn_io  # noqa: E402

    tmp = Path(tempfile.mkdtemp(prefix="skill_csv_"))
    try:
        def make(name, start, cols):
            idx = pd.date_range(start, periods=3 * 1440, freq="1min")
            d = pd.DataFrame({"Date/Time": idx.strftime("%Y-%m-%dT%H:%M")})
            for c in cols:
                d[c] = np.arange(len(idx), dtype=float)
            path = tmp / name
            d.to_csv(path, index=False)
            return path
        f1 = make("m1_LR0100.csv", "2026-07-29", ["SWD [W/m**2]", "DIR [W/m**2]", "DIF [W/m**2]"])
        f2 = make("m2_LR0100.csv", "2026-08-01", ["SWD [W/m**2]", "DIF [W/m**2]"])  # DIR absent
        f3 = make("m1_LR0300.csv", "2026-07-29", ["LWU [W/m**2]"])
        df, _ = bsrn_io.load_export_csvs([f1, f2, f3])
        assert df.index.min() == pd.Timestamp("2026-07-29") and df.index.max() == pd.Timestamp("2026-08-03 23:59")
        assert int(df.SWD.notna().sum()) == 2 * 3 * 1440, "months not stacked"
        assert int(df.DIR.notna().sum()) == 3 * 1440, "month without DIR mishandled"
        assert int(df.LWU.notna().sum()) == 3 * 1440, "LR0300 not merged"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_pangaea_title_matching() -> None:
    sys.path.insert(0, str(SKILL_SCRIPTS))
    import bsrn_io  # noqa: E402

    cases = [  # PANGAEA titles use short names, the station table long ones (SEL, DOM were not found)
        ("Basic and other measurements of radiation at station Selegua (2026-07)", "Selegua, Mexico Solarimetric Station", True),
        ("Ultra-violet measurements from station Selegua (2026-07)", "Selegua, Mexico Solarimetric Station", True),
        ("Basic and other measurements of radiation at Concordia Station (2026-07)", "Concordia Station, Dome C", True),
        ("Basic measurements of radiation at station Granite Island (2026-07)", "Granite Island", True),
        ("Basic and other measurements of radiation at station Lindenberg (2026-07)", "Lin", False),
        ("Basic and other measurements of radiation at station Payerne (2026-07)", "Selegua, Mexico Solarimetric Station", False),
        ("Basic and other measurements of radiation at station Selegua (2026-08)", "Selegua, Mexico Solarimetric Station", False),
    ]
    for title, name, expected in cases:
        got = bsrn_io.title_matches_station(title, name, "2026-07")
        assert got == expected, f"title_matches_station({title!r}, {name!r}) = {got}, expected {expected}"


def _pinned_tab(code: str, tmp: Path) -> tuple[Path | None, str]:
    """Return (path to the verified original .tab, note) or (None, reason to skip)."""
    import gzip
    import hashlib

    doi, name, sha = PINNED[code]
    local = FIXTURES / name
    if local.is_file():
        raw = gzip.decompress(local.read_bytes())
        source = f"local fixture {name}"
    else:
        sys.path.insert(0, str(SKILL_SCRIPTS))
        import bsrn_io  # noqa: E402
        raw = Path(bsrn_io.download_pangaea(doi)).read_bytes()
        source = f"PANGAEA {doi} (no local fixture)"
    if hashlib.sha256(raw).hexdigest() != sha:
        return None, (f"{source} differs from the pinned original (reprocessed version?). "
                      f"Put the original into {local} to run this case.")
    out = tmp / f"{code}_original.tab"
    out.write_bytes(raw)
    return out, source


def _read_tsv(path: Path) -> pd.DataFrame:
    """scan_period writes an empty table as a bare newline."""
    try:
        return pd.read_csv(path, sep="\t")
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def test_online_station_months() -> None:
    os.environ.setdefault("MPLBACKEND", "Agg")
    scan = SKILL_SCRIPTS / "scan_period.py"
    import subprocess

    failures = []
    for code, start, end, steps, confirmed in ONLINE_CASES:
        out = Path(tempfile.mkdtemp(prefix=f"skill_scan_{code}_"))
        try:
            extra = []
            if code in PINNED:
                tab, note = _pinned_tab(code, out)
                if tab is None:
                    print(f"  {code}: SKIPPED: {note}")
                    continue
                print(f"  {code}: using {note}")
                extra = ["--files", str(tab), "--offline"]
            r = subprocess.run([sys.executable, str(scan), "--station", code, "--start", start, "--end", end,
                                "--no-plots", "--out", str(out), *extra], capture_output=True, text=True, timeout=1200)
            if r.returncode != 0:
                failures.append(f"{code}: scan failed: {r.stderr.strip().splitlines()[-1:] or r.stdout[-300:]}")
                continue
            days = _read_tsv(out / "tracker_days.tsv")
            if confirmed:
                got = sorted(days.loc[days["class"] == "confirmed", "local_day"]) if len(days) else []
                if got != sorted(confirmed):
                    failures.append(f"{code}: confirmed tracker days {got}, expected {sorted(confirmed)}")
            else:
                bad = days[days["class"].isin(["confirmed", "probable"])] if len(days) else days
                if len(bad):
                    failures.append(f"{code}: tracker false positives on {', '.join(bad.local_day)}")
            rc = _read_tsv(out / "removal_candidates.tsv")
            if len(rc) and not confirmed:
                if (rc.action == "remove").any():
                    failures.append(f"{code}: {int((rc.action == 'remove').sum())} 'remove' rows on a clean month")
            found = _read_tsv(out / "closure_steps.tsv")
            if found.empty:
                found = pd.DataFrame(columns=["series", "between", "change"])
            for series, between, sign in steps:
                hit = found[(found.series == series) & (found.between == between)]
                if hit.empty or np.sign(hit.change.iloc[0]) != sign:
                    failures.append(f"{code}: expected closure step {series} {between} ({'+' if sign > 0 else '-'}) not found")
            print(f"  {code} {start}..{end}: ok" if not any(f.startswith(code) for f in failures) else f"  {code}: FAILED")
        finally:
            shutil.rmtree(out, ignore_errors=True)
    assert not failures, "\n".join(failures)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--online", action="store_true", help="also run PANGAEA station-month checks")
    a = ap.parse_args()
    tests = [test_vendored_parser_in_sync, test_qc_port_matches_dashboard, test_csv_export_merge,
             test_pangaea_title_matching]
    if a.online:
        tests.append(test_online_station_months)
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:  # report all, then fail
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
    print("skill regression checks passed" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
