# bsrn-event-analysis (Claude skill)

Source of truth for the `bsrn-event-analysis` skill used in the claude.ai project "BSRN event analysis": diagnosis and figures for events in BSRN 1-min radiation data, plus multi-week QC sweeps (`scan_period.py`). The installed claude.ai copy is a build of this folder; claude.ai does not sync from GitHub.

## Layout

```text
skill/
  bsrn-event-analysis/   the skill as uploaded (SKILL.md, scripts/, references/, assets/)
  tests/                 skill_regression_checks.py
  build_zip.py           builds dist/bsrn-event-analysis.zip for upload
```

`scripts/vendor/bsrn_dat_parser.py` is a verbatim copy of `STATION_NAMES`, `_load_station_names_from_bsrn_ids` and `parse_dat_file` from `tools/qc-graphs/bsrn_qc.py`, because the uploaded skill must be self-contained. `scripts/bsrn_qc_port.py` reimplements `compute_solar_auxiliary` and `run_qc_checks`. The tests fail if either drifts from the dashboard.

## Changing the skill

1. Branch from `main`, edit, commit.
2. Run the checks:
   ```text
   python skill/tests/skill_regression_checks.py            # offline, seconds
   python skill/tests/skill_regression_checks.py --online   # PANGAEA station months, minutes
   ```
   The online set holds event-log months without tracker problems (GOB 2026-08, GIM 2026-07, PAR 2026-08, IZA 2026-08, RUN 2025-02/03) and the closure steps known from the event log. A change tuned on one station must still pass them. Add new known cases there.
3. Open a pull request. Merge after review.
4. Build and upload: `python skill/build_zip.py`, then replace the skill in claude.ai with `skill/dist/bsrn-event-analysis.zip`. `BUILD_INFO.txt` in the zip records the commit.
5. Update "Installed version" below.

Changes made in another Claude session (zip or files): put them on a branch as one commit, run the checks, review the PR diff.

## Installed version

| Date | Commit | Note |
|---|---|---|
| 2026-12-02 | (fill in after merge) | SEL review corrections, period scan |

## Data

No station data in this folder. Tests fetch published months from PANGAEA; unpublished months (station-to-archive files, CSV exports) stay out of the repo.
