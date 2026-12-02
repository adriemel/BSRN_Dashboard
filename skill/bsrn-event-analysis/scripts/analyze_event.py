#!/usr/bin/env python3
"""Diagnose a BSRN event window from 1-min data.

Example:
  python analyze_event.py --station IZA --start 2026-09-28T00:00 --end 2026-09-29T00:00 \
      --files LR0100.csv LR0300.csv --out /home/claude/iza_20260928

Writes to --out: diagnostics.md (read this), window.csv, reference.csv, data.pkl (for plot_event.py),
meta.json, event_log_skeleton.md
All times UTC.

Reference modes (--ref-mode):
  median (default) clearest days, shortwave matched by SZA and AM/PM, median across days.
                   A day contributes up to 3 deg SZA beyond its own range (edge value), so event
                   days with a lower noon SZA than the reference days no longer lose those days
                   at midday (that loss caused steps in the reference curve).
  fit              smooth clear-sky curves fitted to the clear minutes of the chosen days (SZA < 88):
                   DIR ln(DIR/Sa) = ln(t0) - tau*m^p (Kasten-Young air mass, p in 0.5-1.0 fitted):
                   broadband tau falls with air mass (spectral hardening), so a constant-tau
                   Beer-Lambert fit underestimates DIR at low sun;
                   SWD, DIF, SWU power law a*Mu0^b (Long and Ackerman 2000); SumSW = DIR_ref*Mu0 + DIF_ref.
                   Each curve is only returned up to the SZA where its binned obs/fit ratio stays within
                   FIT_BIAS_MAX of its value at SZA < 60 and the bins hold data; beyond that
                   (up to SZA 90) the reference is NaN, never extrapolated. Limits are in diagnostics.md.
                   Use for multi-day aerosol episodes (smoke, dust), when the reference days are
                   partly cloudy (median inherits cloud noise), and whenever the reference days differ
                   in aerosol load. Falls back to median if too few clear minutes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bsrn_io  # noqa: E402
from bsrn_qc_port import FLAG_NAMES, SIGMA, flag_summary, run_qc, solar_auxiliary  # noqa: E402

VARS = ["SWD", "DIR", "DIF", "SumSW", "SWU", "LWD", "LWU", "T2", "RH", "P"]


def months_between(a: pd.Timestamp, b: pd.Timestamp):
    m = pd.period_range(a.to_period("M"), b.to_period("M"), freq="M")
    return [(p.year, p.month) for p in m]


def load(code, start, end, files, ref_days, offline=False):
    """Load all months needed for window +/- ref_days. Files cover only their own month(s).
    offline: never contact PANGAEA; use only the months the files contain."""
    frames, metas, st = [], [], None
    if files:
        df, meta, st = bsrn_io.get_month(code, start.year, start.month, files)
        frames.append(df); metas.append(meta)
        covered = set(zip(df.index.year, df.index.month))
    else:
        covered = set()
    want = months_between(start - pd.Timedelta(days=ref_days), end + pd.Timedelta(days=ref_days))
    core = set(months_between(start, end))
    for y, m in want:
        if (y, m) in covered:
            continue
        if offline:
            if (y, m) in core:
                raise FileNotFoundError(f"--offline: month {y}-{m:02d} is in the window but not in the files")
            print(f"[load] offline: reference month {y}-{m:02d} skipped", file=sys.stderr)
            continue
        try:
            df, meta, st = bsrn_io.get_month(code, y, m)
            frames.append(df); metas.append(meta)
        except FileNotFoundError as exc:
            if (y, m) in core:
                raise
            print(f"[load] reference month {y}-{m:02d} unavailable: {exc}", file=sys.stderr)
    if st is None:
        st = bsrn_io.station(code)
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated()]
    return df, metas, st


def daytime_variability(df):
    """Per-day DIR roughness under sun-up; low = clear and stable."""
    d = df[(df.SZA < 80) & df.DIR.notna()]
    g = d.groupby(d.index.date)
    rough = g.DIR.apply(lambda s: s.diff().abs().sum() / max(s.mean(), 1))
    cov = g.DIR.count() / g.size()
    return pd.DataFrame({"roughness": rough, "coverage": cov})


SZA_MATCHED = ("SWD", "DIR", "DIF", "SumSW", "SWU")
SZA_EDGE = 3.0          # deg: how far a reference day may be extended beyond its own SZA range (median mode)
FIT_SZA_MAX = 88.0      # deg: fit range for the clear-sky curves (fit mode)
FIT_MIN_MINUTES = 120   # clear minutes needed for a fit; otherwise median mode
FIT_BIAS_MAX = 0.05     # fit-mode validity: low-sun drift of median(obs/fit) per SZA bin, relative to the core
FIT_CORE_SZA = 60.0     # deg: core range used as the drift baseline (always valid if it holds data)
FIT_BIN = 2.0           # deg: SZA bin width for the validity check
FIT_BIN_MIN = 10        # clear minutes needed in a bin for it to count as tested
MIN_DIR_MINUTES = 600   # fewer DIR minutes in the loaded period: beam counts as missing, reference skipped


def reference_curve(df, event_days, n_ref, ref_days):
    """Pick the n clearest days within +/- ref_days (excluding event days).
    Returns (time-of-day median table, chosen days, ranking)."""
    days = sorted(set(df.index.date) - set(event_days))
    center = event_days[len(event_days) // 2]
    days = [d for d in days if abs((pd.Timestamp(d) - pd.Timestamp(center)).days) <= ref_days]
    var = daytime_variability(df[df.index.normalize().isin(pd.to_datetime(days))])
    var = var[var.coverage > 0.9].sort_values("roughness")
    chosen = list(var.index[:n_ref])
    if not chosen:
        return None, [], var
    sub = df[df.index.normalize().isin(pd.to_datetime(chosen))]
    tod = sub.index.hour * 60 + sub.index.minute
    ref = sub[[c for c in VARS if c in sub.columns]].groupby(tod).median()
    return ref, chosen, var


def reference_for(w, df, chosen, ref):
    """Reference aligned to the window. Shortwave matched by SZA and morning/afternoon
    (removes the sunrise/sunset drift between days); other variables by time of day."""
    out = pd.DataFrame(index=w.index)
    tod = w.index.hour * 60 + w.index.minute
    for v in ref.columns:
        out[v] = ref[v].reindex(tod).values
    am_w = (w.AZ < 180).values
    for v in [c for c in SZA_MATCHED if c in df.columns]:
        curves = []
        for d in chosen:
            day = df.loc[str(d)]
            day = day[day.SZA < 92]
            est = np.full(len(w), np.nan)
            for am in (True, False):
                part = day[(day.AZ < 180) == am].dropna(subset=[v]).sort_values("SZA")
                if len(part) < 10:
                    continue
                sel = (am_w == am) & (w.SZA.values < 92)
                x = w.SZA.values[sel]
                e = np.interp(x, part.SZA.values, part[v].values)  # edge value outside the day's range
                lo, hi = part.SZA.values[0], part.SZA.values[-1]
                est[sel] = np.where((x >= lo - SZA_EDGE) & (x <= hi + SZA_EDGE), e, np.nan)
            curves.append(est)
        if curves:
            with np.errstate(all="ignore"), __import__("warnings").catch_warnings():
                __import__("warnings").simplefilter("ignore", RuntimeWarning)
                med = np.nanmedian(np.vstack(curves), axis=0)
            med = np.where(w.SZA.values >= 92, 0.0, med)
            out[v] = med
    return out


def airmass_ky(sza):
    """Relative optical air mass, Kasten and Young (1989)."""
    z = np.clip(np.asarray(sza, float), 0, 90)
    return 1.0 / (np.cos(np.radians(z)) + 0.50572 * (96.07995 - z) ** -1.6364)


def clear_minutes(df, chosen):
    """Clear, stable-beam minutes of the chosen days: ln(DIR) smooth over 9 min (|2nd difference| < 0.01).
    Smoothness instead of a running-maximum envelope, because DIR changes too fast at low sun for an
    envelope test and those minutes are exactly the ones the low-sun fit needs. Thin, smooth cloud that
    passes this test is removed by the 3-sigma refit."""
    sub = df[df.index.normalize().isin(pd.to_datetime(chosen))]
    sub = sub[(sub.SZA < FIT_SZA_MAX) & (sub.DIR > 20)]
    lnd = np.log(sub.DIR)
    d2 = (lnd.shift(-1) - 2 * lnd + lnd.shift(1)).abs()
    return sub[d2.rolling(9, center=True, min_periods=5).max() < 0.01]


def _refit(x, y, n=2):
    """Linear least squares with n 3-sigma rejection passes. Returns (slope, intercept, keep mask)."""
    keep = np.ones(len(x), bool)
    for _ in range(n):
        b, a = np.polyfit(x[keep], y[keep], 1)
        r = y - (a + b * x)
        keep = np.abs(r) < 3 * r[keep].std()
    b, a = np.polyfit(x[keep], y[keep], 1)
    return b, a, keep


def valid_sza(sza, ratio, am=None):
    """Largest SZA up to which the fit is tested and has no low-sun drift.
    Drift is measured relative to the core (SZA < FIT_CORE_SZA): median(obs/fit) per FIT_BIN bin divided by
    the core median, so a day-to-day offset of the reference days does not count, only a change of shape
    toward low sun. Walk the bins above the core upward; stop at the first bin with >= FIT_BIN_MIN minutes
    and drift > FIT_BIAS_MAX, or at the upper edge of the last bin that holds data.
    With am (bool array, morning minutes) the test runs per half day and the smaller limit wins, since
    sensor azimuth response and horizon often differ between morning and afternoon."""
    sza, ratio = np.asarray(sza), np.asarray(ratio)
    if am is not None:
        am = np.asarray(am, bool)
        return min(valid_sza(sza[h], ratio[h]) for h in (am, ~am))
    core = sza < FIT_CORE_SZA
    ref = np.median(ratio[core]) if core.sum() >= FIT_BIN_MIN else np.median(ratio)
    limit = FIT_CORE_SZA if core.sum() >= FIT_BIN_MIN else 0.0
    for lo in np.arange(FIT_CORE_SZA, FIT_SZA_MAX, FIT_BIN):
        m = (sza >= lo) & (sza < lo + FIT_BIN)
        if m.sum() < FIT_BIN_MIN:
            continue
        if abs(np.median(ratio[m]) / ref - 1) > FIT_BIAS_MAX:
            break
        limit = lo + FIT_BIN
    return float(limit)


def reference_fit(w, df, chosen):
    """Smooth clear-sky reference for the window. Returns (DataFrame, parameter dict) or (None, reason).
    Values are 0 at night (SZA >= 90), NaN between each curve's validity limit and SZA 90."""
    c = clear_minutes(df, chosen)
    if len(c) < FIT_MIN_MINUTES:
        return None, f"only {len(c)} clear minutes on {', '.join(map(str, chosen))} (need {FIT_MIN_MINUTES})"
    out = pd.DataFrame(index=w.index)
    params = {"n_clear_minutes": int(len(c))}
    z_w = w.SZA.values
    night = z_w >= 90
    mu = w.Mu0.clip(lower=0).values

    def finish(v, curve, lim):
        out[v] = np.where(night, 0.0, np.where(z_w <= lim, curve, np.nan))

    # DIR: ln(DIR/Sa) = ln(t0) - tau*m^p, p on a 0.01 grid, best rms in W m-2
    m_c, y = airmass_ky(c.SZA.values), np.log(c.DIR.values / c.Sa.values)
    best = None
    for p in np.arange(0.50, 1.0001, 0.01):
        b, a0, keep = _refit(m_c ** p, y)
        rms = float(np.std(c.DIR.values[keep] - np.exp(a0 + b * m_c[keep] ** p) * c.Sa.values[keep]))
        if best is None or rms < best[0]:
            best = (rms, float(p), a0, b, keep)
    rms, p, a0, b, keep = best
    model = lambda z, sa: np.exp(a0 + b * airmass_ky(z) ** p) * sa  # noqa: E731
    lim = valid_sza(c.SZA.values[keep], c.DIR.values[keep] / model(c.SZA.values[keep], c.Sa.values[keep]),
                    (c.AZ.values < 180)[keep])
    params["DIR"] = {"t0": float(np.exp(a0)), "tau": float(-b), "p": p, "rms_Wm2": rms, "valid_sza": lim}
    finish("DIR", model(z_w, w.Sa.values), lim)
    # SWD, DIF, SWU: a * Mu0^b, log-log fit with 3-sigma refits
    for v in ("SWD", "DIF", "SWU"):
        if v not in c or c[v].notna().sum() < FIT_MIN_MINUTES:
            continue
        cv = c[(c[v] > 1) & (c.Mu0 > 0)]
        lx, ly = np.log(cv.Mu0.values), np.log(cv[v].values)
        bb, aa, keep = _refit(lx, ly)
        fitv = np.exp(aa) * cv.Mu0.values[keep] ** bb
        lim = valid_sza(cv.SZA.values[keep], cv[v].values[keep] / fitv, (cv.AZ.values < 180)[keep])
        params[v] = {"a": float(np.exp(aa)), "b": float(bb),
                     "rms_Wm2": float(np.std(cv[v].values[keep] - fitv)), "valid_sza": lim}
        with np.errstate(invalid="ignore", divide="ignore"):
            finish(v, np.exp(aa) * np.where(mu > 0, mu, np.nan) ** bb, lim)
    if "DIF" in out:
        out["SumSW"] = out.DIR * mu + out.DIF
    return out, params


def closure_baseline(df, event_days):
    """Daily stats of SWD/SumSW for clear, stable sun (SZA 30-80, DIR stable)."""
    m = (df.SZA < 80) & (df.SumSW > 50) & (df.DIR > 200)
    if "DIR_sd" in df:
        m &= df.DIR_sd < 0.02 * df.DIR.clip(lower=1)
    d = df.loc[m, "SWD"] / df.loc[m, "SumSW"]
    g = d.groupby(d.index.date).agg(["count", "min", "median", "max"])
    g = g[g["count"] >= 10]
    others = g[~g.index.isin(event_days)]
    return g, others


def occlusion_events(df):
    """Minutes where one sensor's 1-min minimum collapses while the others prove the sky did not change.
    SWD/DIF: direct beam steady (DIR_min >= 0.95 DIR) -> not a cloud -> handling, shading, bird, cleaning.
    DIR: DIR collapses while SWD stays (SWD_min >= 0.9 SWD) -> pyrheliometer/tracker handling, not cloud.
    SWU is reported separately: ground-level shadows (people, cloud shadows on terrain) are common and less diagnostic."""
    out = []
    sun = df.Mu0 > 0.1
    if {"DIR_min", "DIR"} <= set(df.columns):
        beam = sun & (df.DIR > 200) & (df.DIR_min >= 0.95 * df.DIR)
        for v, thr in (("SWD", 0.6), ("DIF", 0.6), ("SWU", 0.5)):
            if f"{v}_min" in df:
                m = beam & (df[f"{v}_min"] < thr * df[v]) & (df[v] > 20)
                for t in df.index[m]:
                    out.append({"time": t, "param": v, "mean": df.at[t, v], "min": df.at[t, f"{v}_min"],
                                "max": df.at[t, f"{v}_max"], "sd": df.at[t, f"{v}_sd"]})
    if {"DIR_min", "SWD_min"} <= set(df.columns):
        m = sun & (df.DIR > 300) & (df.DIR_min < 0.3 * df.DIR) & (df.SWD_min >= 0.9 * df.SWD)
        for t in df.index[m]:
            out.append({"time": t, "param": "DIR", "mean": df.at[t, "DIR"], "min": df.at[t, "DIR_min"],
                        "max": df.at[t, "DIR_max"], "sd": df.at[t, "DIR_sd"]})
    return pd.DataFrame(out)


def steps(w):
    """Largest 1-min jumps per variable where the sky is demonstrably steady:
    SW/SWU: sun up (SZA<85), DIR>200 and DIR_min>=0.95 DIR on both minutes. LW: any time, reported as-is
    (LW steps at night are usually cloud edges; judge with RH/T2)."""
    rows = []
    if {"DIR_min"} <= set(w.columns):
        st = (w.SZA < 85) & (w.DIR > 200) & (w.DIR_min >= 0.95 * w.DIR)
    else:
        st = (w.SZA < 85) & (w.DIR > 200)
    st = st & st.shift(1, fill_value=False)
    for v in ("SWD", "DIF", "DIR", "SWU", "LWD", "LWU"):
        if v not in w:
            continue
        d = w[v].diff()
        if v not in ("LWD", "LWU"):
            d = d[st]
        if d.dropna().empty:
            continue
        typical = d.abs().median() + 1e-9
        for t, a in d.abs().nlargest(3).items():
            if a > max(10, 8 * typical):
                rows.append({"time": t, "param": v, "jump": round(float(d[t]), 1),
                             "before": w[v].shift(1)[t], "after": w[v][t]})
    return pd.DataFrame(rows)


def fmt(df, floatfmt=1):
    if df is None or len(df) == 0:
        return "(none)\n"
    df = df.copy()
    num = df.select_dtypes("number").columns
    df[num] = df[num].round(floatfmt)
    return df.to_markdown() + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--station", required=True, help="BSRN code (IZA) or name")
    ap.add_argument("--start", required=True, help="UTC, e.g. 2026-09-28T00:00")
    ap.add_argument("--end", required=True, help="UTC, exclusive")
    ap.add_argument("--files", nargs="*", help="user files (CSV exports, PANGAEA .tab or .dat); else PANGAEA")
    ap.add_argument("--ref-days", type=int, default=7, help="search radius for reference days")
    ap.add_argument("--n-ref", type=int, default=3, help="number of clearest reference days")
    ap.add_argument("--ref-mode", choices=("median", "fit"), default="median",
                    help="median: SZA-matched median of the clearest days; fit: smooth clear-sky fit to their clear minutes")
    ap.add_argument("--context-hours", type=float, default=12, help="hours before start included in plot/moisture context")
    ap.add_argument("--out", required=True)
    ap.add_argument("--offline", action="store_true", help="never contact PANGAEA; use only the months in --files")
    a = ap.parse_args()

    start, end = pd.Timestamp(a.start), pd.Timestamp(a.end)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    df, metas, st = load(a.station, start, end, a.files, a.ref_days, a.offline)
    for _c in ("DIR", "DIF", "SWD"):
        if _c not in df.columns:
            df[_c] = np.nan  # component not delivered (e.g. DOM 2022: pyrheliometer failure)
    df = solar_auxiliary(df, st["lat"], st["lon"])
    df = run_qc(df)
    df["ratio"] = df.SWD / df.SumSW.where(df.SumSW > 20)
    df["kt"] = df.SWD / (df.Sa * df.Mu0).where(df.Mu0 > 0.05)
    if {"LWD", "T2"} <= set(df.columns):
        df["eps_eff"] = df.LWD / (SIGMA * (df.T2 + 273.15) ** 4)
    if {"SWU", "SWD"} <= set(df.columns):
        df["albedo"] = (df.SWU / df.SWD).where(df.SWD > 100)

    w = df.loc[start:end - pd.Timedelta("1min")].copy()
    event_days = sorted(set(w.index.date))
    no_dir = int(df["DIR"].notna().sum()) < MIN_DIR_MINUTES
    if no_dir:
        ref, chosen, var = None, [], None  # no direct beam: clear days cannot be ranked
    else:
        ref, chosen, var = reference_curve(df, event_days, a.n_ref, a.ref_days)
    ref_mode, fit_params = "median", None
    if ref is not None:
        rw = reference_for(w, df, chosen, ref)  # also supplies LWD, T2, RH, P (time-of-day median)
        if a.ref_mode == "fit":
            rf, fit_params = reference_fit(w, df, chosen)
            if rf is None:
                print(f"[ref] fit not possible ({fit_params}); using median mode", file=sys.stderr)
                fit_params = None
            else:
                ref_mode = "fit"
                for v in rf.columns:
                    rw[v] = rf[v].values
        for v in rw.columns:
            w[f"{v}_ref"] = rw[v].values

    L = []
    L.append(f"# Diagnostics {st['code']} ({st['name']}) {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC\n")
    L.append(f"Station: {st['lat']:.4f}, {st['lon']:.4f}, {st['elev']:.0f} m; surface {st.get('surface')}; "
             f"topography {st.get('topography')}; scientist {st.get('scientist')}; horizon {st.get('horizon_doi') if isinstance(st.get('horizon_doi'), str) else 'not on PANGAEA'}\n")
    for m in metas:
        L.append(f"Source: {m['source']} {m.get('doi') or m['file']}")
        if m.get("dataset_comment"):
            L.append(f"  Dataset comment: {m['dataset_comment']}")
        for o in m.get("other_datasets", []):
            L.append(f"  Also on PANGAEA: {o['kind']} {o['doi']}")
    up = (w.Mu0 > 0).astype(int).diff()
    rises = [f"{t:%m-%d %H:%M}" for t in w.index[up == 1]]
    sets = [f"{t:%m-%d %H:%M}" for t in w.index[up == -1]]
    L.append(f"\nSolar: SZA min in window {w.SZA.min():.1f} deg; sunrise (SZA 90) {', '.join(rises) or 'not in window'}; "
             f"sunset {', '.join(sets) or 'not in window'} (UTC)\n")

    L.append("## Missing minutes in window\n")
    L.append(fmt(w[[c for c in VARS if c in w and c != "SumSW"]].isna().sum().to_frame("missing").T, 0))

    span = (end - start) / pd.Timedelta("1h")
    res = "10min" if span <= 6 else "30min" if span <= 24 else "1h" if span <= 72 else "3h"
    L.append(f"## {res} means (window)\n")
    cols = [c for c in ["SZA", "SWD", "DIR", "DIF", "ratio", "kt", "SWU", "albedo", "LWD", "LWU", "eps_eff", "T2", "RH", "P"] if c in w]
    L.append(fmt(w[cols].resample(res).mean(), 2))

    if ref is not None:
        if ref_mode == "fit":
            L.append(f"## Event vs reference (clear-sky fit to clear minutes of {', '.join(map(str, chosen))}; LW/met: time-of-day median), {res} means; night rows dropped for SW\n")
            d = fit_params["DIR"]
            L.append(f"Fit ({fit_params['n_clear_minutes']} clear minutes, SZA < {FIT_SZA_MAX:g}): DIR = Sa*{d['t0']:.3f}*exp(-{d['tau']:.3f}*m^{d['p']:.2f}), rms {d['rms_Wm2']:.1f} W m-2, valid to SZA {d['valid_sza']:g}"
                     + "".join(f"; {v} = {p['a']:.0f}*Mu0^{p['b']:.3f}, rms {p['rms_Wm2']:.1f}, valid to SZA {p['valid_sza']:g}" for v, p in fit_params.items() if v in ("SWD", "DIF", "SWU")) + "\n")
            short = {v: p["valid_sza"] for v, p in fit_params.items() if isinstance(p, dict) and p.get("valid_sza", 90) < 90}
            if short and (w.SZA < 90).any() and w.loc[w.SZA < 90, "SZA"].max() > min(short.values()):
                L.append("Reference is NaN beyond each validity limit (low-sun drift > "
                         f"{FIT_BIAS_MAX:.0%} or no clear minutes there); the window reaches SZA {w.loc[w.SZA < 90, 'SZA'].max():.1f}. "
                         "For low-sun events compare with --ref-mode median.\n")
        else:
            L.append(f"## Event vs reference (median of clearest days {', '.join(map(str, chosen))}; SW matched by SZA and AM/PM), {res} means; night rows dropped for SW\n")
        rows = {}
        for v in ("DIR", "DIF", "SWD", "LWD", "T2", "RH"):
            if v in w and f"{v}_ref" in w:
                rows[f"{v}"] = w[v].resample(res).mean()
                rows[f"{v}_ref"] = w[f"{v}_ref"].resample(res).mean()
                if v in ("DIR", "SWD", "DIF"):
                    rows[f"{v}/ref"] = (w[v] / w[f"{v}_ref"].where(w[f"{v}_ref"] > 20)).resample(res).mean()
        L.append(fmt(pd.DataFrame(rows).dropna(how="all"), 2))
        if "DIR_ref" in w:
            rr = (w.DIR / w.DIR_ref.where(w.DIR_ref > 50))
            if rr.notna().any():
                L.append(f"Min DIR/ref: {rr.min():.3f} at {rr.idxmin()} (useful for eclipse maximum, dust/smoke onset)\n")
        L.append("Reference-day ranking (lower roughness = clearer):\n")
        L.append(fmt(var.head(8), 3))
    elif no_dir:
        L.append("## Event vs reference\n")
        L.append(f"(skipped: fewer than {MIN_DIR_MINUTES} DIR minutes in the loaded period, so clear days cannot be "
                 "ranked and no reference, closure or beam-based test is available. Compare against a baseline "
                 "period chosen by hand, e.g. the days before the event.)\n")

    g, others = closure_baseline(df, event_days)
    L.append("## Closure SWD/SumSW, clear stable sun, per day\n")
    if len(others):
        L.append(f"Other days: median-of-medians {others['median'].median():.3f}, lowest min {others['min'].min():.3f}, "
                 f"highest max {others['max'].max():.3f} (n={len(others)} days)\n")
    L.append(fmt(g[g.index.isin(event_days)], 3))

    L.append("## QC flags in window\n")
    fs = flag_summary(w)
    L.append(fmt(fs[fs["any"] > 0].set_index("param"), 0))
    blocks = []
    for p in ("SWD", "DIR", "DIF", "LWD", "SWU", "LWU"):
        q = f"{p}Qc"
        if q not in w:
            continue
        f = w[q].fillna(0).astype(int) != 0
        grp = (f != f.shift()).cumsum()
        for _, s in w[f].groupby(grp[f]):
            if len(s) >= 5:
                bits = sorted({b for v in s[q] for b in range(6) if (int(v) >> b) & 1})
                blocks.append({"param": p, "from": s.index[0], "to": s.index[-1], "minutes": len(s),
                               "flags": "; ".join(FLAG_NAMES[b] for b in bits)})
    L.append("Contiguous flag blocks >= 5 min:\n")
    L.append(fmt(pd.DataFrame(blocks), 0))
    if len(others) and "ratio" in w:
        lo, hi = others["min"].min(), others["max"].max()
        cs = (w.SZA < 80) & (w.SumSW > 50) & (w.DIR > 200)
        if "DIR_min" in w:
            cs &= w.DIR_min >= 0.95 * w.DIR
        out_r = w[cs & ((w.ratio < lo) | (w.ratio > hi))]
        L.append(f"Clear-beam minutes in window with SWD/SumSW outside the other days' range [{lo:.3f}, {hi:.3f}]: {len(out_r)}"
                 + (f" (first {out_r.index[0]}, last {out_r.index[-1]}, extreme {out_r.ratio.iloc[(out_r.ratio-1).abs().argmax()]:.3f})" if len(out_r) else "") + "\n")

    L.append("## Occlusion / handling candidates (1-min min collapses under steady beam), whole loaded period\n")
    oc = occlusion_events(df)
    if len(oc):
        oc["in_window"] = (oc.time >= start) & (oc.time < end)
    if len(oc):
        L.append(fmt(oc[oc.param != "SWU"].set_index("time"), 1))
        n_swu = int((oc.param == "SWU").sum())
        if n_swu:
            L.append(f"SWU minimum collapses under steady beam: {n_swu} minutes (people/vehicles or cloud shadows on the ground; low diagnostic value); "
                     f"in window: {int(((oc.param == 'SWU') & oc.in_window).sum())}\n")
    else:
        L.append("(none)\n")

    L.append("## Steps under steady beam (non-cloud jumps) in window\n")
    sp = steps(w)
    L.append(fmt(sp.set_index("time") if len(sp) else None, 1))

    ctx = df.loc[start - pd.Timedelta(hours=a.context_hours):end - pd.Timedelta("1min")]
    if "RH" in ctx:
        L.append(f"## Moisture and cloud (window plus {a.context_hours:g} h before)\n")
        wet = ctx.RH >= 95
        L.append(f"Minutes RH>=95%: {int(wet.sum())}" + (f" (first {ctx.index[wet][0]}, last {ctx.index[wet][-1]})" if wet.any() else ""))
        if "eps_eff" in ctx:
            L.append("eps_eff = LWD/(sigma T2^4): ~0.95-1.0 overcast low cloud or station in cloud; clear dry sky typically <0.8")
            L.append(fmt(ctx[["T2", "RH", "LWD", "eps_eff"]].resample("1h" if span <= 24 else "3h").mean(), 2))

    text = "\n".join(L)
    (out / "diagnostics.md").write_text(text, encoding="utf-8")
    w.to_csv(out / "window.csv")
    if ref is not None:
        w[[c for c in w.columns if c.endswith("_ref")]].rename(columns=lambda c: c[:-4]).to_csv(out / "reference.csv")
    df.to_pickle(out / "data.pkl")
    meta = {"station": {k: (None if pd.isna(v) else v) for k, v in st.items()},
            "start": str(start), "end": str(end), "sources": metas, "reference_days": [str(d) for d in chosen],
            "reference_mode": ref_mode, "reference_fit": fit_params}
    (out / "meta.json").write_text(json.dumps(meta, default=str, ensure_ascii=False, indent=1), encoding="utf-8")
    cites = "; ".join(m.get("citation") or m["file"] for m in metas)
    (out / "event_log_skeleton.md").write_text(
        f"""## {start:%Y-%m-%d} {st['code']} ({st['name']}): <event title>

- **Window (UTC):** {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}
- **Event type:** <weather | eclipse | dust | smoke | cyclone | instrument | handling | mixed>
- **Verdict:** <one or two sentences>
- **Key evidence:** <3-5 bullets with numbers>
- **Affected parameters / periods:** <param: from-to, nature>
- **Flag recommendation:** <param: period -> bad / suspect / ok>
- **Confidence:** <high / medium / low, and why>
- **Open questions / sent to station scientist:** <...>
- **Data:** {cites}
- **Figure:** <file name>

### BSRN website note
<heading: <Phenomenon> on <d Month yyyy> at BSRN station {st['name']} ({st['code']})>

<one paragraph, 90-160 words, plain language, local times; see references/website_note.md> Download the data here: [<https://doi.org/...>](<https://doi.org/...>)

**Image alt text:** <one sentence, 35-60 words>
**Image title:** <under 8 words>
""", encoding="utf-8")
    print(text)
    print(f"\n[outputs in {out}]")


if __name__ == "__main__":
    main()
