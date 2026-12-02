#!/usr/bin/env python3
"""Scan a multi-day/multi-month period of BSRN 1-min data for instrument and handling problems.

Use when the user asks for a QC sweep ("find all pointing errors in Jul-Sep", "what would you remove in April")
rather than one event window. Complements analyze_event.py (one window, reference days, context).

Example:
  python scan_period.py --station SEL --start 2026-07-01 --end 2026-10-01 \
      --files SEL_2026-07_LR0100.csv SEL_2026-08_LR0100.csv SEL_2026-09_LR0100.csv --offline --out /home/claude/sel_scan

Writes to --out (read summary.md first):
  summary.md            findings, counts, what to look at, thresholds used
  tracker_days.tsv      per local solar day: sunrise, first tracked minute, solar elevation at that minute,
                        proof minutes off-sun, capture step, missing DIR minutes, class
  offsun_episodes.tsv   every off-sun episode (tracker state machine), with proof minutes and bounds
  capture_steps.tsv     tracker capture/loss steps (DIR jumps, DIF opposite, SWD continuous)
  closure_daily.tsv     clear-sky SWD/(DIR cosZ + DIF) per local day, before/after solar noon
  swd_envelope.tsv      SWD runs that are smooth but above the clear-sky envelope, and daylight SWD near 0
  handling.tsv          1-min handling candidates (cloud transients excluded)
  recurring_gaps.tsv    gaps that recur at the same clock time on many days (station filters)
  outages.tsv           periods with >= 3 channels missing, and which channels kept reporting
  closure_steps.tsv     persistent day-to-day steps in clear-sky closure (calibration, cleaning, realignment)
  removal_candidates.tsv   action, parameter, start_utc, end_utc, minutes, reason, confidence (tab separated)
  mornings_*.png        small multiples per local day (SWD, DIR cosZ, DIF, clear-sky DIR cosZ)
  period_overview.png   off-sun windows per day, tracking start elevation, daily closure
  data.pkl              full frame with solar geometry, QC bits, clear-sky curves and tracker evidence
All times UTC. Days are LOCAL SOLAR days (UTC + lon/15 h), so a western station's evening is not split at 00 UTC.

Tracker logic (pyrheliometer and shading ball on one tracker): when the tracker loses the sun, DIR -> ~0 and
DIF -> SWD at the same time, so SWD = DIR cosZ + DIF still closes and the BSRN comparison tests do not flag it.
Off-sun proof needs evidence that the sun reached the pyranometers: SWD above what diffuse alone can give.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bsrn_io  # noqa: E402
from bsrn_qc_port import run_qc, solar_auxiliary  # noqa: E402

# Thresholds (documented in summary.md)
SZA_EVID = 70.0        # deg: evidence minutes only below this SZA (overcast diffuse exceeds 1.5 DIFcs at SZA 75-80, RUN 18 Feb 2025)
KCS_OFF = 0.85         # SWD / clear-sky SWD at or above: beam must be reaching the pyranometers (thin stratus reaches 0.63-0.77, GOB Aug 2026)
FD_OFF = 0.90          # DIF/SWD at or above: shading ball not shading
DIR_OFF = 0.35         # DIR below this fraction of clear-sky DIR: pyrheliometer not on the sun
DIR_ON = 0.50          # DIR above this fraction of clear-sky DIR (with DIF/SWD < 0.7): tracking
MIN_PROOF = 10         # off-sun proof minutes needed for an episode
ENVELOPE = 1.15        # SWD above this times clear-sky SWD while smooth: non-physical candidate
ENV_MIN = 30           # minutes
STEP_THR = 0.01        # persistent clear-sky closure step (3-day medians, windows must not overlap)


def load(code, start, end, files, offline):
    if files:
        df, meta, st = bsrn_io.get_month(code, start.year, start.month, files)
    else:
        if offline:
            raise SystemExit("--offline needs --files")
        frames = []
        for p in pd.period_range(start.to_period("M"), (end - pd.Timedelta("1min")).to_period("M"), freq="M"):
            d, meta, st = bsrn_io.get_month(code, p.year, p.month)
            frames.append(d)
        df = pd.concat(frames).sort_index()
        df = df[~df.index.duplicated()]
    df = df.loc[start:end - pd.Timedelta("1min")]
    if df.empty:
        raise SystemExit(f"No data between {start} and {end}")
    return df, meta, st


def kasten_young(sza):
    return 1 / (np.cos(np.radians(sza)) + 0.50572 * np.clip(96.07995 - sza, 0.1, None) ** -1.6364)


def clear_sky(df):
    """Fit ln(DIR/Sa) = a - b m^p on clear, steadily tracked minutes; DIF clear ~ linear in Mu0."""
    m = kasten_young(df.SZA)
    c = df[(df.SZA < 85) & (df.DIF / df.SWD < 0.2) & (df.SWD_sd < 3) & (df.DIR_sd < 3) & (df.DIR > 200)]
    if len(c) < 200:
        raise SystemExit(f"Only {len(c)} clear tracked minutes: clear-sky fit not possible; extend the period")
    mc = m[c.index]
    best = None
    for p in np.arange(0.4, 1.01, 0.05):
        X = np.vstack([np.ones(len(c)), -mc ** p]).T
        y = np.log(c.DIR / c.Sa)
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
        r = ((X @ coef - y) ** 2).mean()
        if best is None or r < best[0]:
            best = (r, p, coef)
    r, p, (a, b) = best
    dircs = df.Sa * np.exp(a - b * m ** p)
    k = np.nanpercentile(c.DIR / dircs[c.index], 90)
    dircs = dircs * k
    dc = np.polyfit(c.Mu0, c.DIF, 1)
    difcs = np.polyval(dc, df.Mu0).clip(min=20)
    info = dict(n=len(c), p=round(p, 2), t0=round(float(np.exp(a)), 3), tau=round(float(b), 3),
                rms=round(float(np.sqrt(r)), 3), scale=round(float(k), 3))
    return dircs.where(df.SZA < 90), pd.Series(difcs, index=df.index).where(df.SZA < 90), info


def tracker_evidence(df):
    fd = df.DIF / df.SWD
    swdcs = df.DIRcs * df.Mu0 + df.DIFcs
    smooth = df.SWD_sd < 0.02 * df.SWD + 2
    # beam on the pyranometers: SWD near clear-sky AND smooth (thin or breaking cloud gives DIF = SWD at
    # 0.6-0.8 of clear-sky SWD with variable SWD); or a 1-min SWD maximum at clear-sky level
    sun = ((((df.SWD >= KCS_OFF * swdcs) & smooth) | (df.SWD_max >= 0.95 * swdcs)) & (df.SZA < SZA_EVID))
    off = (fd >= FD_OFF) & (df.DIR < DIR_OFF * df.DIRcs) & sun & (df.SWD > 50)
    on = (df.DIR >= DIR_ON * df.DIRcs) & (fd < 0.7) & (df.SZA < 85)
    ev = pd.Series(np.where(off, -1, np.where(on, 1, 0)), index=df.index)
    ev[df.DIR.isna() | df.DIF.isna() | (df.SZA >= 87)] = 0
    return ev


def capture_steps(df):
    v = df[(df.SZA < 88) & df.DIR.notna() & df.DIF.notna() & df.SWD.notna()]
    t = v.index.to_series()
    prev = v.shift(1)
    dt = (t - t.shift(1)).dt.total_seconds() / 60
    dB = v.DIR * v.Mu0 - prev.DIR * prev.Mu0
    dF = v.DIF - prev.DIF
    dS = v.SWD - prev.SWD
    steady = (v.SWD_sd < 0.1 * v.SWD + 15) & (prev.SWD_sd < 0.1 * prev.SWD + 15)
    m = (dt <= 20) & (dB.abs() > 60) & (dF * dB < 0) & (dF.abs() > 0.6 * dB.abs()) & (dS.abs() < 0.35 * dB.abs()) & steady
    s = pd.DataFrame({"t0": t.shift(1)[m], "t1": t[m], "gap_min": (dt[m] - 1).astype(int),
                      "DIR0": prev.DIR[m], "DIR1": v.DIR[m], "DIF0": prev.DIF[m], "DIF1": v.DIF[m],
                      "SWD0": prev.SWD[m], "SWD1": v.SWD[m], "SZA": v.SZA[m].round(1), "AZ": v.AZ[m].round(0)})
    s["kind"] = np.where(s.DIR1 > s.DIR0, "ACQUIRE", "LOSE")
    # large captures/losses only (small ones are cloud edges)
    big = ((s.kind == "ACQUIRE") & (s.DIR0 < 0.4 * s.DIR1)) | ((s.kind == "LOSE") & (s.DIR1 < 0.4 * s.DIR0))
    return s[big].reset_index(drop=True)


def episodes_and_days(df, steps):
    eps, days = [], []
    acq = steps[steps.kind == "ACQUIRE"]
    for day, g in df.groupby("lday"):
        up = g[g.SZA < 90]
        if up.empty:
            continue
        sr = up.index[0]
        ev = g.ev.replace(0, np.nan)
        st = ev.ffill().bfill()
        on = g[g.ev == 1]
        first_on = on.index[0] if len(on) else None
        end = (first_on - pd.Timedelta("1min")) if first_on is not None else up.index[-1]
        w = g.loc[sr:end]
        proof = int((w.ev == -1).sum())
        step = len(acq[(acq.t1 >= sr) & (acq.t1 <= end + pd.Timedelta("6min"))]) > 0
        miss = int(w.DIR.isna().sum())
        elev = round(90 - g.loc[first_on, "SZA"], 1) if first_on is not None else np.nan
        days.append(dict(local_day=str(day), sunrise_utc=sr.strftime("%Y-%m-%d %H:%M"),
                         first_tracked_utc=first_on.strftime("%Y-%m-%d %H:%M") if first_on is not None else "none",
                         elev_first_tracked=elev, window_min=len(w), proof_min=proof, capture_step=step,
                         DIR_missing=miss))
        if st.isna().all():
            continue
        off = st == -1
        blk = (off != off.shift()).cumsum()
        for _, s in g[off].groupby(blk[off]):
            conf = int((s.ev == -1).sum())
            s = s[s.SZA < 90]
            if conf < MIN_PROOF or s.empty:
                continue
            ss = s[s.ev == -1]
            after = g.loc[s.index[-1]:]
            eps.append(dict(local_day=str(day), start_utc=s.index[0], end_utc=s.index[-1],
                            minutes=len(s), proof_min=conf, first_proof=ss.index[0], last_proof=ss.index[-1],
                            from_sunrise=bool((g.loc[:s.index[0]].ev == 1).sum() == 0),
                            to_sunset=bool((after.ev == 1).sum() == 0),
                            elev_end=round(90 - s.SZA.iloc[-1], 1), AZ_end=round(s.AZ.iloc[-1]),
                            DIR_missing=int(s.DIR.isna().sum())))
    D = pd.DataFrame(days)
    E = pd.DataFrame(eps)
    # day classes
    base = D[(D.proof_min == 0) & D.elev_first_tracked.notna()].elev_first_tracked.median()

    affected = set()

    def cls(r):
        if r.proof_min >= 20 and r.capture_step:
            return "confirmed"
        if r.proof_min >= MIN_PROOF:
            return "probable"
        if r.window_min and r.DIR_missing >= 0.8 * r.window_min and r.elev_first_tracked > base + 10:
            return "late start, data missing"
        near = any(abs((pd.Timestamp(r.local_day) - pd.Timestamp(x)).days) <= 2 for x in affected)
        if near and (pd.isna(r.elev_first_tracked) or r.elev_first_tracked > base + 10):
            return "unverifiable (cloud), neighbours affected"
        if r.elev_first_tracked > base + 10 and r.proof_min > 0:
            return "minor"
        return "ok"
    # first pass without neighbours, then neighbours = confirmed/probable days only (not any cloud episode)
    affected = set()
    if len(D):
        D["class"] = D.apply(cls, axis=1)
        affected = set(D[D["class"].isin(["confirmed", "probable"])].local_day)
        D["class"] = D.apply(cls, axis=1)
    return D, E, base


def closure_daily(df):
    c = df[(df.SZA < 70) & (df.SWD_sd < 3) & (df.DIR_sd < 3) & (df.DIR > 0.6 * df.DIRcs) & df.DIF.notna()]
    clo = c.SWD / (c.DIR * c.Mu0 + c.DIF)
    pm = c.solar_hour >= 12
    t = clo.groupby([c.lday, pm.map({False: "AM", True: "PM"})]).agg(["median", "count"]).unstack()
    t.columns = [f"{a}_{b}" for a, b in t.columns]
    return t.round(3)


def runs(mask, minlen=1):
    m = mask.astype(bool)
    b = (m != m.shift()).cumsum()
    out = []
    for _, g in mask[m].groupby(b[m]):
        if len(g) >= minlen:
            out.append((g.index[0], g.index[-1], len(g)))
    return out


def swd_envelope(df):
    swdcs = df.DIRcs * df.Mu0 + df.DIFcs
    rows = []
    hi = (df.SZA < 75) & (df.SWD > ENVELOPE * swdcs) & (df.SWD_sd < 5)
    for a, b, n in runs(hi, ENV_MIN):
        g = df.loc[a:b]
        rows.append(dict(kind="smooth SWD above clear-sky envelope", start_utc=a, end_utc=b, minutes=n,
                         SWD_mean=round(g.SWD.mean()), SWDcs_mean=round(swdcs.loc[a:b].mean()),
                         SZA_range=f"{g.SZA.min():.0f}-{g.SZA.max():.0f}"))
    lo = (df.SZA < 70) & (df.SWD_min < 5)
    for a, b, n in runs(lo, 1):
        g = df.loc[a:b]
        rows.append(dict(kind="daylight SWD minimum < 5 W/m2", start_utc=a, end_utc=b, minutes=n,
                         SWD_mean=round(g.SWD.mean()), SWDcs_mean=round(swdcs.loc[a:b].mean()),
                         SZA_range=f"{g.SZA.min():.0f}-{g.SZA.max():.0f}"))
    return pd.DataFrame(rows)


def handling(df):
    d = df[df.SZA < 80]
    r = []
    m1 = (d.DIR_min < 0.5 * d.DIR) & (d.DIR > 300) & (d.SWD_min > 0.9 * d.SWD)       # DIR dip, SWD steady
    m2 = (d.DIF_min < 0.5 * d.DIF) & (d.DIF > 80) & (d.DIR_min > 0.95 * d.DIR) & (d.DIR > 300)  # DIF dome touched
    m3 = (d.DIF > 0.9 * d.SWD) & (d.DIR.isna()) & (d.SWD > 0.8 * (d.DIRcs * d.Mu0 + d.DIFcs)) & (d.SWD_sd < 5)
    lw = df.LWD - df.LWD.rolling(31, center=True, min_periods=10).median()
    # cloud passages move LWD by tens of W/m2 within minutes (IZA 27 Aug 2026): require a steady clear beam
    clearbeam = (df.SZA < 80) & (df.DIR > 0.7 * df.DIRcs) & (df.DIR_sd < 5)
    m4 = (lw.abs() > 20) & clearbeam.rolling(11, center=True, min_periods=6).min().astype(bool)
    for name, m, par in [("DIR 1-min collapse with SWD steady", m1, "DIR"),
                         ("DIF 1-min collapse with beam steady", m2, "DIF"),
                         ("DIF unshaded in clear sky while DIR missing (maintenance)", m3, "DIF"),
                         ("LWD spike > 20 W/m2 vs 31-min median", m4, "LWD")]:
        for a, b, n in runs(m.reindex(df.index, fill_value=False), 1):
            r.append(dict(kind=name, parameter=par, start_utc=a, end_utc=b, minutes=n))
    return pd.DataFrame(r)


def recurring_gaps(df, chans=("SWD", "DIR", "DIF", "LWD", "T2", "RH", "P")):
    rows = []
    ndays = df.lday.nunique()
    for c in chans:
        if c not in df:
            continue
        starts = [a for a, b, n in runs(df[c].isna(), 5)]
        if not starts:
            continue
        s = pd.Series(starts)
        slot = s.dt.floor("30min").dt.strftime("%H:%M")
        vc = slot.value_counts()
        for k, n in vc.items():
            if n >= max(5, 0.3 * ndays):
                rows.append(dict(parameter=c, start_slot_utc=k, days=int(n), share=round(n / ndays, 2)))
    return pd.DataFrame(rows)


def outages(df, chans=("SWD", "DIR", "DIF", "LWD", "T2", "RH", "P"), min_chans=3, minlen=30):
    have = [c for c in chans if c in df]
    nmiss = df[have].isna().sum(axis=1)
    rows = []
    for a, b, n in runs(nmiss >= min_chans, minlen):
        g = df.loc[a:b, have]
        rows.append(dict(start_utc=a, end_utc=b, minutes=n,
                         missing=";".join(c for c in have if g[c].isna().mean() > 0.9),
                         still_reporting=";".join(c for c in have if g[c].isna().mean() < 0.1)))
    return pd.DataFrame(rows)


def closure_steps(clo, thr=STEP_THR, w=3):
    """Day-to-day jumps in the AM and PM median closure that persist (median of w valid days before vs after).
    Tested on known steps: RUN 2/6 Mar 2025 (+0.039/-0.035), GOB 10 Aug 2026 (+0.011). Aerosol episodes
    (dust: circumsolar light in DIR) also shift clear-sky closure by ~0.02 with alternating sign (IZA Aug 2026)."""
    rows = []
    for col in ("median_AM", "median_PM"):
        if col not in clo:
            continue
        n = clo[col.replace("median", "count")]
        x = clo[col][n >= 20].dropna()
        for i in range(w, len(x) - w + 1):
            b, a = x.iloc[i - w:i], x.iloc[i:i + w]
            before, after = b.median(), a.median()
            # persistent: the two windows do not overlap
            if abs(after - before) >= thr and (a.min() > b.max() or a.max() < b.min()):
                rows.append(dict(series=col[-2:], pos=i, between=f"{x.index[i - 1]} / {x.index[i]}",
                                 before=round(before, 3), after=round(after, 3), change=round(after - before, 3)))
    r = pd.DataFrame(rows)
    if not len(r):
        return r
    r = r.drop_duplicates(["series", "between"])
    # keep the largest change of runs of consecutive candidates
    r = r.reset_index(drop=True)
    r["_grp"] = (r.series != r.series.shift()) | (r.pos.diff() != 1)
    r["_grp"] = r["_grp"].cumsum()
    r = r.loc[r.groupby("_grp").change.apply(lambda c: c.abs().idxmax())]
    return r.drop(columns=["_grp", "pos"])


def removal_candidates(D, E, env, hnd):
    rows = []
    # only a capture step proves the tracker was off; proof minutes alone can still be thin cloud
    cmap = {"confirmed": ("remove", "high"), "probable": ("flag_suspect", "medium"),
            "unverifiable (cloud), neighbours affected": ("flag_suspect", "low"), "minor": ("flag_suspect", "low")}
    for _, r in D.iterrows():
        if r["class"] not in cmap or r.first_tracked_utc == "none" and r["class"] != "probable":
            continue
        act, conf = cmap[r["class"]]
        end = (pd.Timestamp(r.first_tracked_utc) - pd.Timedelta("1min")) if r.first_tracked_utc != "none" else None
        rows.append(dict(action=act, parameter="DIR;DIF", start_utc=r.sunrise_utc,
                         end_utc=end.strftime("%Y-%m-%d %H:%M") if end is not None else "sunset",
                         minutes=r.window_min, reason=f"tracker off-sun from sunrise ({r['class']}, {r.proof_min} proof min)",
                         confidence=conf))
    for _, e in E[~E.from_sunrise].iterrows() if len(E) else []:
        rows.append(dict(action="flag_suspect", parameter="DIR;DIF", start_utc=e.start_utc.strftime("%Y-%m-%d %H:%M"),
                         end_utc=e.end_utc.strftime("%Y-%m-%d %H:%M"), minutes=e.minutes,
                         reason=f"tracker off-sun episode during the day ({e.proof_min} proof min); check for cloud",
                         confidence="low"))
    for _, r in env.iterrows() if len(env) else []:
        rows.append(dict(action="remove" if r.kind.startswith("smooth") else "flag_suspect", parameter="SWD",
                         start_utc=r.start_utc.strftime("%Y-%m-%d %H:%M"), end_utc=r.end_utc.strftime("%Y-%m-%d %H:%M"),
                         minutes=r.minutes, reason=f"{r.kind}: SWD {r.SWD_mean} vs clear-sky {r.SWDcs_mean} W/m2, SZA {r.SZA_range}",
                         confidence="medium"))
    for _, r in hnd.iterrows() if len(hnd) else []:
        rows.append(dict(action="flag_suspect", parameter=r.parameter, start_utc=r.start_utc.strftime("%Y-%m-%d %H:%M"),
                         end_utc=r.end_utc.strftime("%Y-%m-%d %H:%M"), minutes=r.minutes, reason=r.kind, confidence="low"))
    return pd.DataFrame(rows, columns=["action", "parameter", "start_utc", "end_utc", "minutes", "reason", "confidence"])


def plots(df, D, clo, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    days = sorted(df.lday.unique())
    for i in range(0, len(days), 36):
        chunk = days[i:i + 36]
        nc = 6
        nr = int(np.ceil(len(chunk) / nc))
        fig, axs = plt.subplots(nr, nc, figsize=(nc * 3.2, nr * 2.2), sharey=True, squeeze=False)
        for ax, d in zip(axs.flat, chunk):
            g = df[(df.lday == d) & (df.SZA < 95)]
            x = g.solar_hour
            ax.plot(x, g.SWD, c="k", lw=.7)
            ax.plot(x, g.DIR * g.Mu0, c="#E69F00", lw=.7)
            ax.plot(x, g.DIF, c="#0072B2", lw=.7)
            ax.plot(x, g.DIRcs * g.Mu0, c="#E69F00", lw=.6, ls=":")
            off = g[g.ev == -1]
            ax.scatter(off.solar_hour, np.full(len(off), -40), c="r", s=1.5)
            ax.set_title(str(d), fontsize=7, pad=1)
            ax.set_ylim(-60, 1300)
            ax.set_xlim(5, 19)
            ax.tick_params(labelsize=6)
            ax.grid(alpha=.3)
        for ax in list(axs.flat)[len(chunk):]:
            ax.axis("off")
        fig.suptitle("x: local solar hour. SWD black, DIR cosZ orange, DIF blue, clear-sky DIR cosZ dotted, "
                     "red dots: off-sun proof minutes", fontsize=8)
        fig.tight_layout()
        fig.savefig(out / f"mornings_{i // 36 + 1:02d}.png", dpi=90)
        plt.close(fig)
    fig, axs = plt.subplots(1, 3, figsize=(16, 5.5))
    ax = axs[0]
    colors = {"confirmed": "#B5523B", "probable": "#D18F1D", "late start, data missing": "#8E949B",
              "unverifiable (cloud), neighbours affected": "#C9C3DB", "minor": "#5C9BCF"}
    for _, r in D.iterrows():
        if r["class"] not in colors:
            continue
        s = pd.Timestamp(r.sunrise_utc)
        e = pd.Timestamp(r.first_tracked_utc) if r.first_tracked_utc != "none" else s + pd.Timedelta("12h")
        ax.barh(pd.Timestamp(r.local_day), (e - s).total_seconds() / 3600, left=s.hour + s.minute / 60,
                height=.8, color=colors[r["class"]])
    ax.invert_yaxis()
    ax.set_xlabel("UTC hour (start = sunrise)")
    ax.set_title("off-sun from sunrise, per day", loc="left")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=v, label=k) for k, v in colors.items()], fontsize=6.5, frameon=False, loc="lower right")
    ax = axs[1]
    Dd = D.set_index(pd.to_datetime(D.local_day))
    ax.scatter(Dd.index, Dd.elev_first_tracked, s=8, c=np.where(Dd.capture_step, "#B5523B", "#BDBDBD"))
    ax.set_ylabel("solar elevation at first tracked minute (deg)")
    ax.set_title("red: clear-sky capture step", loc="left")
    ax.grid(alpha=.3)
    ax = axs[2]
    if len(clo):
        ci = clo.copy()
        ci.index = pd.to_datetime(ci.index)
        for col, c in [("median_AM", "#0E8A8A"), ("median_PM", "#B5523B")]:
            if col in ci:
                n = ci[col.replace("median", "count")]
                ax.plot(ci.index[n >= 20], ci[col][n >= 20], "o-", ms=3, lw=.7, c=c, label=col[-2:])
        ax.axhline(1, c="k", lw=.5)
        ax.legend(frameon=False, fontsize=7)
    ax.set_title("clear-sky closure SWD/(DIR cosZ+DIF)", loc="left")
    ax.grid(alpha=.3)
    for a in axs[1:]:
        a.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        for l in a.get_xticklabels():
            l.set_rotation(30)
    fig.tight_layout()
    fig.savefig(out / "period_overview.png", dpi=110)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--station", required=True)
    ap.add_argument("--start", required=True, help="UTC, e.g. 2026-07-01")
    ap.add_argument("--end", required=True, help="UTC, exclusive")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--offline", action="store_true", help="never contact PANGAEA")
    ap.add_argument("--no-plots", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    for f in a.files or []:
        if not Path(f).is_file():
            raise SystemExit(f"File not found: {f}")
    start, end = pd.Timestamp(a.start), pd.Timestamp(a.end)
    if end <= start:
        raise SystemExit("--end must be after --start")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    df, meta, st = load(a.station, start, end, a.files, a.offline)
    lat, lon = float(st["lat"]), float(st["lon"])
    df = solar_auxiliary(df, lat, lon)
    df = run_qc(df)
    shift = pd.Timedelta(hours=lon / 15)
    loc = df.index + shift
    df["lday"] = loc.date
    df["solar_hour"] = loc.hour + loc.minute / 60
    missing_stats = [c for c in ["SWD_sd", "DIR_sd", "DIF_sd", "LWD_sd", "SWD_min", "SWD_max", "DIR_min", "DIF_min"]
                     if c not in df or df[c].notna().mean() < 0.5]
    for c in ["SWD", "DIR", "DIF", "LWD"]:
        sd = c + "_sd"
        if sd in missing_stats:
            # no sd delivered ("Basic measurements" datasets): proxy = mean abs 1-min change over 3 min
            df[sd] = df[c].diff().abs().rolling(3, center=True, min_periods=2).mean()
    for c in ["SWD_min", "SWD_max", "DIR_min", "DIF_min"]:
        if c not in df:
            df[c] = np.nan
    df["DIRcs"], df["DIFcs"], fit = clear_sky(df)
    df["ev"] = tracker_evidence(df)
    steps = capture_steps(df)
    D, E, base = episodes_and_days(df, steps)
    clo = closure_daily(df)
    env = swd_envelope(df)
    hnd = handling(df)
    gaps = recurring_gaps(df)
    outg = outages(df)
    csteps = closure_steps(clo)
    rem = removal_candidates(D, E, env, hnd)

    opt = dict(sep="\t", index=False)
    D.to_csv(out / "tracker_days.tsv", **opt)
    E.to_csv(out / "offsun_episodes.tsv", **opt)
    steps.to_csv(out / "capture_steps.tsv", **opt)
    clo.to_csv(out / "closure_daily.tsv", sep="\t")
    env.to_csv(out / "swd_envelope.tsv", **opt)
    hnd.to_csv(out / "handling.tsv", **opt)
    gaps.to_csv(out / "recurring_gaps.tsv", **opt)
    outg.to_csv(out / "outages.tsv", **opt)
    csteps.to_csv(out / "closure_steps.tsv", **opt)
    rem.to_csv(out / "removal_candidates.tsv", **opt)
    df.to_pickle(out / "data.pkl")
    if not a.no_plots:
        plots(df, D, clo, out)

    vc = D["class"].value_counts().to_dict() if len(D) else {}
    acq = steps[steps.kind == "ACQUIRE"]
    lines = [f"# Period scan {st['code']} {start:%Y-%m-%d} to {end:%Y-%m-%d} UTC", "",
             f"Station {lat:.3f}, {lon:.3f}; local solar day = UTC {lon / 15:+.1f} h. Source: {meta.get('source', '')} {meta.get('doi', '')}",
             f"Clear-sky DIR fit: {fit}",
             (f"Statistics columns not delivered: {', '.join(missing_stats)}. sd replaced by a 3-min |change| proxy; "
              "tests needing 1-min min/max (SWD_max beam evidence, DIR/DIF collapse handling, daylight SWD minima) did not run."
              if missing_stats else "All sd/min/max columns present."), "",
             "## Tracker", "",
             f"Day classes: {vc}",
             f"Median solar elevation at first tracked minute on days without off-sun proof: {base:.1f} deg",
             f"Off-sun episodes (>= {MIN_PROOF} proof minutes): {len(E)}; from sunrise: {int(E.from_sunrise.sum()) if len(E) else 0}",
             f"Capture steps: {len(acq)}; solar elevation at capture median {90 - acq.SZA.median():.1f} deg, "
             f"range {90 - acq.SZA.max():.1f}-{90 - acq.SZA.min():.1f}" if len(acq) else "Capture steps: 0",
             "Constant capture elevation across weeks points to geometry (open-loop pointing offset, sun-sensor capture "
             "range or obstruction), not a clock-time event. Test obstruction vs configuration with the season in which "
             "the morning sun crosses the same azimuth band.", "",
             "## Closure (clear sky, per local day, AM/PM)", "",
             "Look for steps (calibration, cleaning, realignment) and slow drifts. See closure_daily.tsv.",
             f"Persistent steps >= {STEP_THR} (3-day medians, non-overlapping). Steps of alternating sign are usually aerosol (dust changes circumsolar light in DIR): check AOD before calling them instrument steps:", csteps.to_string(index=False) if len(csteps) else "none",
             f"Period median AM {clo.get('median_AM', pd.Series(dtype=float)).median():.3f}, "
             f"PM {clo.get('median_PM', pd.Series(dtype=float)).median():.3f}" if len(clo) else "No clear minutes.", "",
             "## Outages (>= 3 channels missing >= 30 min)", "",
             outg.to_string(index=False) if len(outg) else "none",
             "A channel still reporting through an outage of the others is suspect (same incident): check it.", "",
             "## SWD envelope", "", f"{len(env)} runs (swd_envelope.tsv). Daylight minima < 5 W/m2 can be dark thunderstorms: "
             "check T2/RH/LWD before removing.", "",
             "## Handling candidates", "", f"{len(hnd)} runs (handling.tsv). Cloud transients are excluded by requiring a "
             "steady partner channel; still check each against the minute table.", "",
             "## Recurring gaps (station filters, not events)", "", gaps.to_string(index=False) if len(gaps) else "none", "",
             "## Removal candidates", "",
             f"{len(rem)} rows in removal_candidates.tsv (tab separated). These are CANDIDATES: review each against the "
             "figures, reclassify cloud cases, and add instrument problems the scan cannot see (e.g. outages of other channels).", "",
             "## Thresholds", "",
             f"evidence SZA < {SZA_EVID}; off-sun: DIF/SWD >= {FD_OFF}, DIR < {DIR_OFF} DIRcs, SWD >= {KCS_OFF} SWDcs and smooth "
             f"(or SWD_max >= 0.95 SWDcs); day class 'probable' (proof minutes, no capture step) is flag_suspect only; on-sun: DIR >= {DIR_ON} DIRcs and DIF/SWD < 0.7; "
             f"episode >= {MIN_PROOF} proof minutes; envelope {ENVELOPE} x clear-sky SWD for >= {ENV_MIN} min with SWD_sd < 5."]
    (out / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines))
    print(f"\n[outputs in {out}]")


if __name__ == "__main__":
    main()
