---
name: "bsrn-event-analysis"
description: Analyze a specific event or anomaly in BSRN (Baseline Surface Radiation Network) 1-minute radiation data and produce a publication-quality figure plus a written diagnosis. Use whenever the user names a BSRN station (code like IZA, LIN, NYA, or a place name) together with a date, phenomenon or "weird pattern" - eclipses, Saharan dust, wildfire smoke, volcanic aerosol, tropical cyclones/typhoons, fog or station-in-cloud, snow/frost/dew on domes, cleaning or handling artifacts, tracker failures, closure (SWD vs DIR·cosZ+DIF) failures, QC flag blocks - or asks to "look at", "explain", "plot" or "check" BSRN data for a day. Fetches data from PANGAEA automatically or uses uploaded station-to-archive (.dat) files or CSV exports, runs the BSRN QC tests identical to the BSRN_Dashboard, compares against clear reference days, researches the local synoptic situation, and writes an event-log entry.
---

# BSRN event analysis

Turn "something happened at station X on day Y" into (1) a defensible diagnosis from the minute data, (2) a figure fit for a LinkedIn post or the BSRN website, (3) an event-log entry ending with a ready-to-paste note for the BSRN website. The user is the PANGAEA BSRN data curator: domain peer, wants numbers, confidence levels, blunt verdicts, no padding.

## Workflow

### 1. Pin down the request
Need: station, UTC window, phenomenon (if known). If the station is given as a place, resolve it with `python scripts/bsrn_io.py <name> <year> <month>` (prints station metadata and the PANGAEA datasets for that month). If the window is unclear, start with the whole UTC day plus the preceding evening; narrow later. Ask only if station or date is genuinely ambiguous.

### 2. Get the data
- If the user uploaded files (CSV exports `*_LR0100_*.csv` + `*_LR0300_*.csv`, a PANGAEA `.tab`, or a station-to-archive `xxxMMYY.dat(.gz)`), pass them with `--files`. CSV exports for several months can be passed together; add `--offline` to use only the files (reference months missing from the files are then skipped, a missing event month stops the run).
- Otherwise the scripts search PANGAEA ("Basic and other measurements of radiation at station <name> (YYYY-MM)") and download the textfile. BSRN data on PANGAEA is open; no token needed.
- If the month is not on PANGAEA yet, the script stops with a clear message: ask the user for the .dat or CSV exports. Neighbouring months (for reference days) are fetched when available and skipped silently when not.
- The `.dat` parser is vendored from the user's BSRN_Dashboard repo (`scripts/vendor/`); if it fails on an unusual file, say so and ask for CSV exports.

### 3. Run the diagnostics
```bash
cd <skill>/scripts
python analyze_event.py --station IZA --start 2026-09-28T00:00 --end 2026-09-29T00:00 \
    [--files f1 f2] [--ref-days 7] [--n-ref 3] [--context-hours 12] --out /home/claude/<code>_<yyyymmdd>
```
Read `diagnostics.md` fully. It contains:
- source DOI, **the dataset's own comment** (PIs often document events there, e.g. "solar eclipse affected DIR 18-20 UTC": use it, cite it), other PANGAEA datasets for that month (synop, radiosonde, ozone, UV: fetch them with `bsrn_io.download_pangaea(doi)` when they would help, e.g. synop cloud/weather codes for fog or rain, radiosonde for inversion height)
- missing minutes; window means (auto resolution)
- **event vs reference**: median of the clearest days within ±ref-days; shortwave is matched by SZA and AM/PM so sunrise/sunset drift between days does not create fake deviations. Ratios here quantify eclipses, dust/smoke extinction, cloud effects.
- **closure SWD/SumSW** for clear stable beam, event day vs all other days of the month, and the count of clear-beam minutes outside the other days' range
- QC flags (bit-identical to BSRN_Dashboard `run_qc_checks`) and contiguous flag blocks
- For multi-day aerosol episodes (smoke, dust), when the reference days differ in aerosol load, or when they are partly cloudy (the median inherits their cloud noise, e.g. wet-season tropics), add --ref-mode fit. Fit curves stop (NaN) where the fit is untested or drifts at low sun; the limits are in diagnostics.md. For sunrise/sunset events (low-sun eclipses) compare with the median mode, which also keeps the AM/PM asymmetry of the station.
- **occlusion/handling candidates**: 1-min minimum of SWD/DIF collapsing while DIR_min proves the beam was steady, or DIR collapsing while SWD stayed (pyrheliometer/tracker handling). SWU collapses are reported only as a count (ground shadows are common).
- steps under a steady beam (non-cloud jumps)
- moisture/cloud context including hours before the window: RH, T2, effective emissivity LWD/σT⁴

Then dig further with your own pandas on `data.pkl` (full loaded period, solar geometry and QC columns included) wherever the summary raises a question. Typical follow-ups: minute-level table around a step; same clock time on neighbouring days; sd/min/max channels; DIR vs DIF timing; albedo change; day-to-day comparison of a suspicious feature to test "recurring vs one-off". `references/signatures.md` lists discriminating tests per phenomenon: read it before concluding.

### 3b. Period scans (QC sweeps over weeks or months)
When the request is a sweep rather than one event ("find all tracker problems in Jul-Sep", "what would you remove in April"), run `scan_period.py` first, then analyze_event.py on the windows it points to:
```bash
python scan_period.py --station SEL --start 2026-07-01 --end 2026-10-01 [--files ...] [--offline] --out /home/claude/<code>_scan
```
Read `summary.md`. Outputs are **candidates**: check each against `mornings_*.png` and the minute data before recommending anything. Only day class `confirmed` (off-sun proof plus a capture step) is a removal candidate; `probable` (proof minutes, no capture step) is suspect, because thin cloud can mimic it. The summary says which tests could not run (PANGAEA datasets have no 1-min min/max; some have no sd). Closure steps of alternating sign are usually aerosol, not instruments. Days are local solar days (UTC + lon/15 h). Use `--offline` with user files so the scripts never mix in PANGAEA versions of the same months.

### 4. Research the synoptic and physical context
Always do this, with web search, before writing the verdict. The station is worldwide, so sources and search language depend on the region: read `references/weather_context.md` and pick the right national service, regional press language, and event-specific sources (NHC/JTWC/JMA/IMD/BoM/RSMC La Réunion for cyclones, CAMS/AERONET/MODIS for dust and smoke, VAAC/GVP for volcanoes, NASA/timeanddate for eclipse geometry). Search for the specific date in the local language; get the day before as well, since overnight conditions often explain morning artifacts. Cite what you retrieve.

### 5. Decide and write
Separate three things explicitly: **atmosphere** (real signal), **instrument/measurement** (dome contamination, tracker, ventilation, thermal offset), **handling** (cleaning, maintenance, obstruction). Most interesting cases are mixtures. Give each claim a confidence level and say what evidence would change it. If the physical explanation is a hypothesis the data cannot separate (e.g. wet pyrheliometer window vs residual aerosol), say so and name the test that would. Push back if the user's premise does not survive the data.

Chat answer structure (dense, no padding, no em dashes):
1. Verdict in 1-3 sentences.
2. Evidence: numbered, with numbers and UTC times; small tables where they beat prose.
3. Context: synoptic situation with citations.
4. Handling recommendation: per parameter and period (bad / suspect / ok), and what to ask the station scientist (contact is in the station table).
5. Figure, then the event-log entry, then the BSRN website note.

### 6. Make the figure
```bash
python plot_event.py --run /home/claude/<run> --panels sw,ratio,lw,met,qc \
   --title "<Station>, <date>: <one-line finding>" \
   --highlight "start|end|label" --annotate "time|PARAM|text" \
   [--ref --ref-vars DIR,SWD] [--local-offset H --local-label "local time (XXX)"] \
   [--start ... --end ...] [--size wide|square|tall|slide] --out /mnt/user-data/outputs/<CODE>_<yyyymmdd>_<topic>
```
Writes PNG (300 dpi) and SVG. Recipes in `references/plot_recipes.md`.

SYNOP (LR1000) panels: `pres`, `wdir`, `wspd`, `synmet` with `--synop <DOI | .tab | LR1000 CSV | auto>` (repeatable); they combine with radiation panels in one figure. If radiation is missing for the event (e.g. power loss in a typhoon), drop `--run` and give `--station --start --end` for a SYNOP-only figure. The script prints the pressure minimum, the largest 3-h tendencies (window end times) and whether ff is a running mean; use those numbers in the text. `--footer-extra` adds a non-data source (e.g. storm track) to the footer. Choose panels for the story, not everything: an eclipse needs `sw` with `--ref`; a closure problem needs `sw,ratio`; fog/in-cloud needs `lw,met`. Always view the PNG before presenting and fix overlaps, misleading axes or a cluttered legend. Keep titles factual. The footer carries the dataset citation automatically (PANGAEA) or "preliminary (not yet published)" for user files: keep it, since figures leave this context. Colours live in `STYLE` at the top of plot_event.py (Okabe-Ito, colour-blind safe); the scheme is provisional until the user settles on one.

### 7. Event-log entry and website note
Fill `event_log_skeleton.md` from the run folder and present it as a file named `<CODE>_<yyyymmdd>_event.md` alongside the figure (present_files). If the project knowledge contains an event log, check it first for earlier entries on the same station or recurring patterns and mention them.

The entry ends with `### BSRN website note`: the exact text for the accordion on https://bsrn.awi.de/surface-radiation-measurements/ (heading, one paragraph ending with the download line, image alt text, image title). Follow `references/website_note.md` for register, length and structure; fetch the page once per session to match the newest published entries. Public register: plain language, local times, no QC or flag content unless the artifact is the story. If the event is not worth publishing, write "not suitable for the website: <reason>" instead. Show the note in the chat answer as well, after the event-log summary.

## Conventions and pitfalls
- All BSRN times are UTC; the minute label is the measurement minute as delivered (match the user's dashboard, which uses the same convention).
- Solar geometry is the BSRN-Toolbox Iqbal/Spencer formulation (same as the QC dashboard), adequate for QC; do not mix in other solar-position libraries for flag decisions.
- Reference days are chosen by DIR roughness; if the month is cloudy throughout, the reference is weak: say so and consider `--ref-days 15` or a neighbouring month.
- High-altitude and polar stations: effective emissivity thresholds and "clear-sky" DIR levels differ; judge against the station's own clear days, not textbook values.
- PANGAEA citation text is in `meta.json`; use it verbatim when the user wants a caption.
- Don't repeat routine flag noise (closure flags during broken cloud are expected from sensor response-time differences) as a finding.
