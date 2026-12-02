#!/usr/bin/env python3
"""Publication plot for a BSRN event. Run analyze_event.py first (uses its --out folder).

Example:
  python plot_event.py --run /home/claude/iza_20260928 --panels sw,ratio,lw,met \
     --title "Izaña (IZA), 28 September 2026" --finding "Wet instruments after a night in cloud" \
     --highlight "2026-09-28T07:46|2026-09-28T08:29|SWD dome contaminated" \
     --annotate "2026-09-28T08:29|SWD|dome cleaned" --ref --size wide --out /mnt/user-data/outputs/IZA_20260928

Panels: sw (SWD, DIR, DIF, SumSW), lw (LWD, LWU), ratio (SWD/SumSW + other-days band),
        met (T2, RH, wet-bulb T), up (SWU, albedo), qc (flag rug). Times UTC.
SYNOP panels (LR1000, need --synop): pres (pressure), wdir (wind direction, unwrapped so a
        rotation is one continuous curve), wspd (wind speed), synmet (T, dew point, visibility).
        --synop takes a PANGAEA DOI, a .tab file, a BSRN_Dashboard LR1000 CSV export, or "auto"
        (search PANGAEA for the station's SYNOP datasets in the window). Repeatable.
        Without --run (e.g. radiation missing), give --station, --start and --end and use SYNOP panels only.

SYNOP-only example:
  python plot_event.py --station ISH --start 2026-07-09 --end 2026-07-12T12:00 --synop 10.1594/PANGAEA.998065 \\
     --panels pres,wdir,wspd,synmet --local-offset 9 --local-label "local time (JST = UTC+9)" \\
     --title "Ishigakijima (ISH), 9 to 12 July 2026" --finding "Typhoon passes east of the station" \\
     --out /mnt/user-data/outputs/ISH_20260710_typhoon

Title block: line 1 bold = station and period (--title), line 2 = finding (--finding),
line 3 small grey = station metadata (--subtitle overrides). A --title of the form
"<station, period>: <finding>" without --finding is split at the first ": ".
Annotations: 'time|PARAM|text[|dx_hours[|dy_frac]]' (dx/dy shift the label box).
Layout margins are fixed in inches (LAYOUT), so title gap and footer space do not
change with --size.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import textwrap
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.ticker  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

# House palette (2026-10). SW colours set by the curator; the rest chosen to match (muted, distinct).
STYLE = {
    "SWD": "#0E8A8A", "DIR": "#D18F1D", "DIF": "#CC5C9A", "SumSW": "#8E949B",
    "LWD": "#B5523B", "LWU": "#7A5C45", "SWU": "#9C6FA8", "T2": "#B5523B", "RH": "#5C9BCF",
    "ratio": "#333333", "ref": "#8E949B", "highlight": "#C9C3DB", "highlight_alpha": 0.55,
    "band": "#E3E3E3", "divider": "#BDBDBD", "meta": "#555555", "foot": "#666666",
    "font": "DejaVu Sans",
}
LW_MAIN, LW_REF = 1.4, 1.0           # points: observations / reference and derived curves
# fixed margins in inches (about 100 px per inch on screen)
LAYOUT = {"top_pad": 0.12, "line1": 0.27, "line2": 0.23, "line3": 0.17, "title_gap": 0.22,
          "local_axis": 0.42, "xaxis": 0.48, "foot_gap": 0.18, "foot_line": 0.135, "bottom_pad": 0.07}
FOOT_FS = 8
LEG = {"loc": "upper left", "fontsize": 8, "frameon": True, "facecolor": "white", "edgecolor": "none",
       "framealpha": 0.85, "borderaxespad": 0.3}
# met panel: legend lower left in reserved empty space (y-axis extended downwards) so it never masks curves
MET_LEGEND_PAD = 0.30   # fraction of the data range added below the lowest T value
SIZES = {"wide": (12, 7.5), "square": (8, 8.5), "tall": (8, 11), "slide": (13.33, 7.5)}
LABEL = {"SWD": "Global (SWD)", "DIR": "Direct normal (DIR)", "DIF": "Diffuse (DIF)", "SumSW": "DIR·cos(SZA)+DIF",
         "LWD": "Long-wave down (LWD)", "LWU": "Long-wave up (LWU)", "SWU": "Short-wave up (SWU)"}
# ---- SYNOP (LR1000)
STYLE.update({"pres": "#333333", "dd": "#0E8A8A", "ff": "#D18F1D", "Tsyn": "#B5523B", "Td": "#CC5C9A", "vis": "#5C9BCF"})
SYNOP_MAP = {  # PANGAEA short header / BSRN_Dashboard export header -> column
    "TTT": "Tsyn", "PPPP": "pres", "TdTdTd": "Td", "dd": "dd", "ff": "ff", "VV": "VV",
    "Temperature, air": "Tsyn", "Pressure, atmospheric": "pres", "Dew/frost point": "Td",
    "Wind direction": "dd", "Wind speed": "ff", "Horizontal visibility": "VV",
}
COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def vv_to_km(c):
    """WMO code table 4377 (horizontal visibility VV) -> km; NaN for unused codes 51-55."""
    if pd.isna(c):
        return np.nan
    c = int(c)
    if c <= 50:
        return c / 10
    if c <= 55:
        return np.nan
    if c <= 80:
        return c - 50.0
    if c <= 89:
        return 30.0 + (c - 80) * 5
    return {90: 0.0, 91: 0.05, 92: 0.2, 93: 0.5, 94: 1, 95: 2, 96: 4, 97: 10, 98: 20, 99: 50}.get(c, np.nan)


def _synop_frame(df):
    df.columns = [c if c == "Date/Time" else SYNOP_MAP.get(re.sub(r"\s*\[.*?\]\s*$", "", c).strip())
                  for c in df.columns]
    df = df.loc[:, [c is not None for c in df.columns]]
    df["Date/Time"] = pd.to_datetime(df["Date/Time"])
    df = df.set_index("Date/Time").sort_index()
    df = df[~df.index.duplicated()].apply(pd.to_numeric, errors="coerce")
    if "VV" in df:
        df["vis"] = df.VV.map(vv_to_km)
    return df


def load_synop(spec, st, t0, t1):
    """Return (frame, [citations], pressure label) for one --synop spec."""
    sys.path.insert(0, str(Path(__file__).parent))
    import bsrn_io
    if spec == "auto":
        frames, cites, plab = [], [], "Pressure"
        m = pd.Timestamp(t0).to_period("M")
        while m <= pd.Timestamp(t1).to_period("M"):
            hits = [d for d in bsrn_io.search_pangaea(st, m.year, m.month) if d.get("kind") == "synop"]
            if not hits:
                print(f"[synop] none on PANGAEA for {st['code']} {m}", file=sys.stderr)
            for d in hits:
                f, c, plab = load_synop(d["doi"], st, t0, t1); frames.append(f); cites += c
            m += 1
        if not frames:
            raise SystemExit("No SYNOP data found on PANGAEA for the window; pass the LR1000 CSV export with --synop.")
        return pd.concat(frames), cites, plab
    doi = re.search(r"10\.1594/PANGAEA\.\d+", spec)
    path = bsrn_io.download_pangaea(doi.group(0)) if doi and not Path(spec).exists() else Path(spec)
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if text.startswith("/*"):
        head, _, body = text.partition("*/\n")
        m = re.search(r"Citation:\t(.*?)\n", head)
        cite = re.sub(r"\s*\(DOI registration in progress\)", "", m.group(1)).strip() if m else ""
        plab = "Pressure, reduced to sea level" if re.search(r"PPPP[^\n]*reduced to sea level", head) else "Pressure"
        return _synop_frame(pd.read_csv(io.StringIO(body), sep="\t", dtype=str)), [cite] if cite else [], plab
    return (_synop_frame(pd.read_csv(path, dtype=str)),
            [f"BSRN station {st['code']}, LR1000 synoptic observations, preliminary (not yet published)"], "Pressure")


def unwrap_dir(dd):
    """Put the 360/0 cut into the emptiest sector of the window, so rotations plot as continuous curves."""
    d = dd.dropna()
    if d.empty:
        return dd, 0
    cnt = np.bincount((d.values.astype(int) % 360) // 10, minlength=36)
    best, run, start, best_start = 0, 0, 0, int(np.argmin(cnt))
    for k in range(72):  # longest circular run of empty 10-degree bins
        if cnt[k % 36] == 0:
            if run == 0:
                start = k
            run += 1
            if run > best:
                best, best_start = run, start
        else:
            run = 0
    cut = ((best_start + min(best, 36) / 2) * 10) % 360 if best else best_start * 10 + 5
    return ((dd - cut) % 360) + cut, cut



def parse_triplets(items, n):
    out = []
    for it in items or []:
        parts = it.split("|")
        if len(parts) < n:
            raise SystemExit(f"Bad spec '{it}', need {n} fields separated by |")
        out.append(parts[: n - 1] + ["|".join(parts[n - 1:])])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", help="analyze_event.py output folder (omit for SYNOP-only figures)")
    ap.add_argument("--station", help="station code; needed without --run")
    ap.add_argument("--synop", action="append", help="PANGAEA DOI, .tab, LR1000 CSV export or 'auto' (repeatable)")
    ap.add_argument("--footer-extra", help="extra source sentence appended to the footer, e.g. storm track source")
    ap.add_argument("--panels", default="sw,lw", help="comma list: sw,lw,ratio,met,up,qc,pres,wdir,wspd,synmet")
    ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--title", help="line 1 (bold): station and period")
    ap.add_argument("--finding", help="line 2: phenomenon and magnitude")
    ap.add_argument("--subtitle", help="line 3 (small, grey): station metadata; default from station table")
    ap.add_argument("--highlight", action="append", help="'start|end|label' shaded span (repeatable)")
    ap.add_argument("--annotate", action="append", help="'time|PARAM|text' arrow on a series (repeatable)")
    ap.add_argument("--ref", action="store_true", help="overlay reference-day medians (dashed grey) on sw panel")
    ap.add_argument("--ref-vars", default="DIR,SWD", help="which variables get a reference overlay")
    ap.add_argument("--no-sumsw", action="store_true")
    ap.add_argument("--local-offset", type=float, help="hours; adds a local-time axis on top, e.g. 1 for WEST")
    ap.add_argument("--local-label", default="local time")
    ap.add_argument("--size", default="wide", choices=SIZES)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--html", action="store_true", help="also write interactive Plotly HTML (if plotly installed)")
    ap.add_argument("--out", required=True, help="output path stem, no extension")
    a = ap.parse_args()

    if a.run:
        run = Path(a.run)
        df = pd.read_pickle(run / "data.pkl")
        meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
        st = meta["station"]
        t0 = pd.Timestamp(a.start or meta["start"]); t1 = pd.Timestamp(a.end or meta["end"])
        ref = pd.read_csv(run / "reference.csv", index_col=0, parse_dates=True) if (run / "reference.csv").exists() else None
        ref_label = "clear-sky fit" if meta.get("reference_mode") == "fit" else "clear reference days"
    else:
        if not (a.station and a.start and a.end):
            raise SystemExit("Without --run give --station, --start and --end.")
        sys.path.insert(0, str(Path(__file__).parent))
        import bsrn_io
        st = bsrn_io.station(a.station)
        meta = {"station": st, "sources": []}
        t0, t1 = pd.Timestamp(a.start), pd.Timestamp(a.end)
        df = pd.DataFrame(index=pd.date_range(t0, t1, freq="1min"))
        ref, ref_label = None, "clear reference days"
    w = df.loc[t0:t1].copy()
    syn_cites, plab = [], "Pressure"
    if a.synop:
        frames = []
        for spec in a.synop:
            f, c, plab = load_synop(spec, st, t0, t1); frames.append(f); syn_cites += c
        sy = pd.concat(frames); sy = sy[~sy.index.duplicated()].sort_index().loc[t0:t1]
        w = w.join(sy[[c for c in sy.columns if c not in w.columns]], how="outer")
    if ref is not None:
        ref = ref.reindex(w.index)

    panels = [p.strip() for p in a.panels.split(",") if p.strip()]
    heights = {"sw": 3, "lw": 1.6, "ratio": 1.3, "met": 1.4, "up": 1.4, "qc": 1.0,
               "pres": 1.5, "wdir": 1.1, "wspd": 1.1, "synmet": 1.3}
    need = {"pres": "pres", "wdir": "dd", "wspd": "ff", "synmet": "Tsyn"}
    for p in panels:
        if p in need and need[p] not in w:
            raise SystemExit(f"Panel '{p}' needs SYNOP data: add --synop (DOI, file or auto).")
    plt.rcParams.update({"font.family": STYLE["font"], "font.size": 10, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.grid": True, "grid.color": "#E6E6E6",
                         "grid.linewidth": 0.6, "legend.frameon": False, "svg.fonttype": "none"})
    fig, axes = plt.subplots(len(panels), 1, figsize=SIZES[a.size], sharex=True,
                             gridspec_kw={"height_ratios": [heights[p] for p in panels], "hspace": 0.12})
    axes = np.atleast_1d(axes)
    ax_of = dict(zip(panels, axes))
    lw = LW_MAIN

    for p, ax in ax_of.items():
        if p == "sw":
            for v in ("DIR", "SWD", "DIF"):
                if v in w:
                    ax.plot(w.index, w[v], color=STYLE[v], lw=lw, label=LABEL[v])
            if not a.no_sumsw and "SumSW" in w:
                ax.plot(w.index, w.SumSW, color=STYLE["SumSW"], lw=LW_REF, ls=":", label=LABEL["SumSW"])
            if a.ref and ref is not None:
                for i, v in enumerate(a.ref_vars.split(",")):
                    if v in ref:
                        ax.plot(w.index, ref[v].values, color=STYLE[v], lw=LW_REF, ls="--", alpha=0.6,
                                label=f"{v}, {ref_label}")
            ax.set_ylabel("W m$^{-2}$"); ax.set_ylim(bottom=min(-10, np.nanmin(w[["SWD", "DIR", "DIF"]].values) - 5))
            ax.legend(ncol=2, **LEG)
        elif p == "lw":
            for v in ("LWD", "LWU"):
                if v in w:
                    ax.plot(w.index, w[v], color=STYLE[v], lw=lw, label=LABEL[v])
            ax.set_ylabel("W m$^{-2}$"); ax.legend(ncol=2, **LEG)
        elif p == "up":
            if "SWU" in w:
                ax.plot(w.index, w.SWU, color=STYLE["SWU"], lw=lw, label=LABEL["SWU"])
            ax.set_ylabel("W m$^{-2}$"); ax.legend(**LEG)
            if "albedo" in w:
                ax2 = ax.twinx(); ax2.plot(w.index, w.albedo, color="#444", lw=LW_REF, ls=":", label="albedo")
                ax2.set_ylim(0, 0.6); ax2.set_ylabel("albedo"); ax2.grid(False)
        elif p == "ratio":
            r = w.ratio.where((w.SZA < 85) & (w.SumSW > 50))
            # band from other days, same definition as diagnostics
            m = (df.SZA < 80) & (df.SumSW > 50) & (df.DIR > 200)
            if "DIR_min" in df:
                m &= df.DIR_min >= 0.95 * df.DIR
            other = df.loc[m & ~df.index.normalize().isin(pd.to_datetime(sorted(set(w.index.date)))), "ratio"]
            if len(other):
                lo, hi = np.nanpercentile(other, [0.5, 99.5])
                ax.axhspan(lo, hi, color=STYLE["band"], alpha=0.6, lw=0, label="other days, clear beam (99%)")
            ax.axhline(1, color="#888", lw=0.6)
            ax.plot(w.index, r, color=STYLE["ratio"], lw=LW_MAIN, label="SWD / (DIR·cos SZA + DIF)")
            lo_lim = np.nanmin([0.8, np.nanpercentile(r.dropna(), 1) if r.notna().any() else 0.8])
            hi_lim = np.nanmax([1.2, np.nanpercentile(r.dropna(), 99) if r.notna().any() else 1.2])
            ax.set_ylim(max(0.5, lo_lim - 0.03), min(1.6, hi_lim + 0.03))
            ax.set_ylabel("closure"); ax.legend(ncol=2, **LEG)
        elif p == "met":
            if "T2" in w:
                ax.plot(w.index, w.T2, color=STYLE["T2"], lw=lw, label="T (2 m)")
                ax.set_ylabel("°C", color=STYLE["T2"])
                if "RH" in w:
                    T, R = w.T2, w.RH
                    Tw = (T*np.arctan(0.151977*(R+8.313659)**0.5)+np.arctan(T+R)-np.arctan(R-1.676331)
                          +0.00391838*R**1.5*np.arctan(0.023101*R)-4.686035)
                    ax.plot(w.index, Tw, color=STYLE["T2"], lw=LW_REF, ls=":", label="wet-bulb T (Stull 2011)")
            if "RH" in w:
                ax2 = ax.twinx(); ax2.plot(w.index, w.RH, color=STYLE["RH"], lw=lw, label="RH")
                ax2.set_ylim(0, 105); ax2.set_ylabel("RH %", color=STYLE["RH"]); ax2.grid(False)
                ax2.spines["right"].set_visible(True)
                h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels()
                lo, hi = np.nanmin(w.T2.values), np.nanmax(w.T2.values)
                if "Tw" in locals():
                    lo = min(lo, np.nanmin(Tw.values))
                pad = (hi - lo) * MET_LEGEND_PAD
                ax.set_ylim(lo - pad, hi + 0.06 * (hi - lo))
                # RH axis: map its 0-100 % onto the part of the panel above the legend strip
                frac = pad / (hi - lo + pad + 0.06 * (hi - lo))
                ax2.set_ylim(-105 * frac / (1 - frac), 105); ax2.set_yticks([0, 50, 100])
                leg = ax.legend(h1 + h2, l1 + l2, ncol=3, **{**LEG, "loc": "lower left"})
                leg.remove(); ax2.add_artist(leg)  # draw above the twin-axis RH line
        elif p == "pres":
            P = w.pres
            tmin = P.idxmin()
            ax.plot(w.index, P, color=STYLE["pres"], lw=lw,
                    label=f"{plab} (min {P.min():.0f} hPa, {tmin:%d %b %H:%M} UTC)")
            r = max(P.max() - P.min(), 4)
            ax.set_ylim(P.min() - 0.08 * r, P.max() + 0.28 * r)  # headroom for the legend
            ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(nbins=5, integer=True))
            ax.set_ylabel("hPa"); ax.legend(**LEG)
            ps = P.rolling(31, center=True, min_periods=15).mean(); d3 = ps - ps.shift(180)
            if d3.notna().any():
                print(f"[synop] pressure min {P.min():.1f} hPa first {tmin}, last {P[P == P.min()].index[-1]}; "
                      f"max 3-h fall {d3.min():+.1f} hPa ending {d3.idxmin()}, max 3-h rise {d3.max():+.1f} hPa ending {d3.idxmax()}")
        elif p == "wdir":
            w["dd_u"], cut = unwrap_dir(w.dd)
            ax.scatter(w.index, w.dd_u, s=1.2, color=STYLE["dd"], lw=0, label="Wind direction (from)")
            lo, hi = np.nanmin(w.dd_u), np.nanmax(w.dd_u)
            step = 90 if hi - lo > 100 else 45
            ticks = [t for t in range(0, 765, step) if cut <= t <= cut + 360]
            ax.set_yticks(ticks); ax.set_yticklabels([COMPASS[(t % 360) // 45] for t in ticks])
            rng = max(hi - lo, 40)
            ax.set_ylim(lo - 0.35 * rng, hi + 0.08 * rng)  # strip below the data for the legend
            ax.set_ylabel("from"); ax.legend(**{**LEG, "loc": "lower left", "markerscale": 6})
        elif p == "wspd":
            tmax = w.ff.idxmax()
            ax.plot(w.index, w.ff, color=STYLE["ff"], lw=lw,
                    label=f"Wind speed (max {w.ff.max():.0f} m/s, {tmax:%d %b %H:%M} UTC)")
            ax.set_ylim(0, w.ff.max() * 1.25 + 1); ax.set_ylabel("m/s"); ax.legend(**LEG)
            if w.ff.dropna().diff().abs().max() <= 1:
                print("[synop] ff never changes by more than 1 unit per minute: a running mean, not 1-min values")
        elif p == "synmet":
            ax.plot(w.index, w.Tsyn, color=STYLE["Tsyn"], lw=lw, label="T")
            if "Td" in w:
                ax.plot(w.index, w.Td, color=STYLE["Td"], lw=lw, label="Dew point")
            ax.set_ylabel("°C", color=STYLE["Tsyn"])
            lo = np.nanmin(w[[c for c in ("Tsyn", "Td") if c in w]].values); hi = np.nanmax(w.Tsyn.values)
            pad = (hi - lo) * MET_LEGEND_PAD
            ax.set_ylim(lo - pad, hi + 0.06 * (hi - lo))
            h1, l1 = ax.get_legend_handles_labels(); host = ax
            if "vis" in w and w.vis.notna().any():
                ax2 = ax.twinx(); ax2.plot(w.index, w.vis, color=STYLE["vis"], lw=LW_REF, label="Visibility (VV code → km)")
                vmax = np.nanmax(w.vis.values) * 1.06
                frac = pad / (hi - lo + pad + 0.06 * (hi - lo))
                ax2.set_ylim(-vmax * frac / (1 - frac), vmax); ax2.set_ylabel("visibility km", color=STYLE["vis"])
                ax2.set_yticks([t for t in ax2.get_yticks() if 0 <= t <= vmax]); ax2.grid(False)
                ax2.spines["right"].set_visible(True)
                h2, l2 = ax2.get_legend_handles_labels(); h1, l1 = h1 + h2, l1 + l2; host = ax2
            leg = ax.legend(h1, l1, ncol=3, **{**LEG, "loc": "lower left"})
            if host is not ax:
                leg.remove(); host.add_artist(leg)
        elif p == "qc":
            params = [q for q in ("SWD", "DIR", "DIF", "LWD", "SWU", "LWU") if f"{q}Qc" in w and (w[f"{q}Qc"].fillna(0) != 0).any()] or ["SWD"]
            for i, q in enumerate(params):
                f = w[f"{q}Qc"].fillna(0).astype(int)
                hit = w.index[f != 0]
                ax.scatter(hit, np.full(len(hit), i), marker="|", s=40, color=STYLE.get(q, "#333"), lw=0.8)
            ax.set_yticks(range(len(params))); ax.set_yticklabels(params, fontsize=7)
            ax.set_ylim(-0.7, len(params) - 0.3); ax.set_ylabel("QC flag", fontsize=8); ax.grid(False)

    for s0, s1, lab in parse_triplets(a.highlight, 3):
        for ax in axes:
            ax.axvspan(pd.Timestamp(s0), pd.Timestamp(s1), color=STYLE["highlight"], alpha=STYLE["highlight_alpha"], lw=0, zorder=0)
        axes[0].text(pd.Timestamp(s0) + (pd.Timestamp(s1) - pd.Timestamp(s0)) / 2, 0.985, lab, transform=axes[0].get_xaxis_transform(),
                     ha="center", va="top", fontsize=8, color="#333",
                     bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "none", "alpha": 0.85})
    for item in (a.annotate or []):
        parts = item.split("|"); tt, param, text = parts[:3]
        dx = pd.Timedelta(hours=float(parts[3])) if len(parts) > 3 else pd.Timedelta(0)
        dy = float(parts[4]) if len(parts) > 4 else 0.18
        t = pd.Timestamp(tt)
        tgt = next((ax_of[k] for k, vs in (("sw", ("SWD", "DIR", "DIF", "SumSW")), ("lw", ("LWD", "LWU")),
                                             ("up", ("SWU",)), ("met", ("T2", "RH")), ("ratio", ("ratio",)),
                                             ("pres", ("pres",)), ("wdir", ("dd",)), ("wspd", ("ff",)), ("synmet", ("Tsyn", "Td")))
                    if k in ax_of and param in vs), axes[0])
        col = "dd_u" if param == "dd" and "dd_u" in w else param
        y = w[col].get(t, np.nan) if col in w else np.nan
        if np.isnan(y):
            tgt.axvline(t, color="#333", lw=0.6, ls="--"); tgt.text(t, 0.95, " " + text, transform=tgt.get_xaxis_transform(), fontsize=8.5, va="top")
        else:
            ylo, yhi = tgt.get_ylim()
            tgt.annotate(text, (t, y), xytext=(t + dx, y + dy * (yhi - ylo)), fontsize=8.5, ha="center", va="center",
                         bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "none", "alpha": 0.85},
                         arrowprops={"arrowstyle": "->", "lw": 0.7, "color": "#333"})

    ax = axes[-1]
    span = t1 - t0
    if span <= pd.Timedelta("8h"):
        ax.xaxis.set_major_locator(mdates.HourLocator()); ax.xaxis.set_minor_locator(mdates.MinuteLocator(byminute=[15, 30, 45]))
    elif span <= pd.Timedelta("2D"):
        ax.xaxis.set_major_locator(mdates.HourLocator(byhour=range(0, 24, 3)))
    elif span <= pd.Timedelta("6D"):
        ax.xaxis.set_major_locator(mdates.HourLocator(byhour=range(0, 24, 6)))
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(ax.xaxis.get_major_locator(), show_offset=span <= pd.Timedelta("2D")))
    ax.set_xlabel("UTC"); ax.set_xlim(t0, t1)
    if a.local_offset is not None:
        sec = axes[0].secondary_xaxis("top", functions=(lambda x: x + a.local_offset / 24, lambda x: x - a.local_offset / 24))
        if span <= pd.Timedelta("8h"):
            sec.xaxis.set_major_locator(mdates.HourLocator())
        elif span <= pd.Timedelta("6D"):
            sec.xaxis.set_major_locator(mdates.HourLocator(byhour=range(0, 24, 3 if span <= pd.Timedelta("2D") else 6)))
        else:
            sec.xaxis.set_major_locator(mdates.DayLocator())
        sec.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M" if span <= pd.Timedelta("1D") else "%d %H:%M")); sec.tick_params(labelsize=8)
        sec.set_xlabel(a.local_label, fontsize=8, labelpad=2)

    # ---- title block (3 lines), footer with divider, margins fixed in inches
    title, finding = a.title, a.finding
    if title and not finding and ": " in title:
        title, finding = title.split(": ", 1)
    if not title:
        same = t0.normalize() == (t1 - pd.Timedelta("1min")).normalize()
        period = f"{t0:%d %B %Y}" if same else f"{t0:%d %b} to {t1 - pd.Timedelta('1min'):%d %b %Y}"
        title = f"{st['name']} ({st['code']}), {period}"
    sub = a.subtitle or (f"BSRN station {st['code']} · {st['lat']:.3f}°, {st['lon']:.3f}°, {st['elev']:.0f} m a.s.l."
                         f" · 1-min data · times UTC")
    W, H = fig.get_size_inches(); L = LAYOUT
    y = L["top_pad"]
    fig.text(0.01, 1 - y / H, title, fontsize=13, fontweight="bold", va="top", ha="left")
    y += L["line1"]
    if finding:
        fig.text(0.01, 1 - y / H, finding, fontsize=11, va="top", ha="left", color="#222")
        y += L["line2"]
    fig.text(0.01, 1 - y / H, sub, fontsize=8.5, va="top", ha="left", color=STYLE["meta"])
    y += L["line3"] + L["title_gap"] + (L["local_axis"] if a.local_offset is not None else 0)
    top = 1 - y / H

    cites = [s.get("citation") for s in meta["sources"] if s.get("citation")]
    if {"sw", "lw", "ratio", "met", "up", "qc"} & set(panels) and not cites:
        cites = [f"BSRN station {st['code']}, preliminary (not yet published)"]
    cites += [c for c in syn_cites if c not in cites]
    foot = "Data: " + "; ".join(cites or [f"BSRN station {st['code']}"]) + " · Baseline Surface Radiation Network (bsrn.awi.de)"
    if a.footer_extra:
        foot += ". " + a.footer_extra
    lines = textwrap.wrap(foot, width=int(0.98 * W * 72 / (FOOT_FS * 0.52)))
    yb = L["bottom_pad"]
    fig.text(0.01, yb / H, "\n".join(lines), fontsize=FOOT_FS, color=STYLE["foot"], va="bottom", ha="left", linespacing=1.3)
    yb += L["foot_line"] * len(lines) + 0.06
    fig.add_artist(Line2D([0.01, 0.99], [yb / H] * 2, transform=fig.transFigure, color=STYLE["divider"], lw=0.6))
    yb += L["foot_gap"] + L["xaxis"]
    right = 0.93 if any(p in panels for p in ("met", "up", "synmet")) else 0.97
    fig.subplots_adjust(left=0.07, right=right, top=top, bottom=yb / H)

    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out.with_suffix(".png"), dpi=a.dpi)
    fig.savefig(out.with_suffix(".svg"))
    print(f"wrote {out.with_suffix('.png')} and .svg")

    if a.html:
        try:
            import plotly.graph_objects as go
            from plotly.subplots import make_subplots
        except ImportError:
            print("plotly not installed; skipped HTML"); return
        vars_ = [v for v in ("SWD", "DIR", "DIF", "SumSW", "LWD", "LWU", "SWU", "ratio", "T2", "RH") if v in w]
        f = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.5, 0.25, 0.25], vertical_spacing=0.04)
        for v in vars_:
            row = 1 if v in ("SWD", "DIR", "DIF", "SumSW", "SWU") else 2 if v in ("LWD", "LWU") else 3
            f.add_trace(go.Scattergl(x=w.index, y=w[v], name=v, line={"width": 1, "color": STYLE.get(v, "#333")}), row=row, col=1)
        f.update_layout(title=title + (": " + finding if finding else ""), template="plotly_white", height=800, hovermode="x unified")
        f.write_html(out.with_suffix(".html"), include_plotlyjs="cdn")
        print(f"wrote {out.with_suffix('.html')}")


if __name__ == "__main__":
    main()
