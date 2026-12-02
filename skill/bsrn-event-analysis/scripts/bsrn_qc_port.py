"""Solar geometry + BSRN recommended QC (Long & Dutton), ported from
adriemel/BSRN_Dashboard tools/qc-graphs/bsrn_qc.py (compute_solar_auxiliary,
run_qc_checks) so flags are identical to the curation dashboard.
Changes vs upstream: adds solar azimuth (AZ); maps P -> unused; T2 QC column kept.
Bits: 0 <phys 1 >phys 2 <rare 3 >rare 4 <comparison 5 >comparison
"""
import numpy as np
import pandas as pd

LT_PHYSICAL_POSSIBLE, GT_PHYSICAL_POSSIBLE = 0, 1
LT_EXTREMELY_RARE, GT_EXTREMELY_RARE = 2, 3
LT_COMPARISON, GT_COMPARISON = 4, 5
FLAG_NAMES = {0: "< phys. possible", 1: "> phys. possible", 2: "< extremely rare",
              3: "> extremely rare", 4: "< comparison", 5: "> comparison"}
SIGMA = 5.67e-8


def _gamma(doy):
    return 2 * np.pi * (doy - 1) / 365.0


def solar_auxiliary(df: pd.DataFrame, lat: float, lon: float) -> pd.DataFrame:
    """Adds SZA, Mu0, AZ (deg from N, clockwise), Sa, SumSW. Iqbal 1983 / Spencer 1971."""
    doy = df.index.dayofyear.values.astype(float)
    g = _gamma(doy)
    ecc = (1.000110 + 0.034221 * np.cos(g) + 0.001280 * np.sin(g)
           + 0.000719 * np.cos(2 * g) + 0.000077 * np.sin(2 * g))
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g)
            - 0.006758 * np.cos(2 * g) + 0.000907 * np.sin(2 * g)
            - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eot = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                    - 0.014615 * np.cos(2 * g) - 0.04089 * np.sin(2 * g))
    hours = df.index.hour + df.index.minute / 60.0
    ha = np.deg2rad(((hours * 60 + eot + 4 * lon) / 4.0 - 180))
    la = np.deg2rad(lat)
    cz = np.clip(np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(ha), -1, 1)
    sza = np.rad2deg(np.arccos(cz))
    sz = np.sin(np.deg2rad(sza))
    with np.errstate(invalid="ignore", divide="ignore"):
        caz = np.clip((np.sin(decl) - np.sin(la) * cz) / (np.cos(la) * sz), -1, 1)
    az = np.rad2deg(np.arccos(caz))
    az = np.where(np.sin(ha) > 0, 360 - az, az)
    df["SZA"], df["Mu0"], df["AZ"] = sza, np.clip(cz, 0, None), az
    df["Sa"] = 1367.0 * ecc
    df["SumSW"] = (df["DIF"] + df["DIR"] * df["Mu0"]) if {"DIF", "DIR"} <= set(df.columns) else np.nan
    return df


def run_qc(df: pd.DataFrame) -> pd.DataFrame:
    """Verbatim logic of upstream run_qc_checks. Adds <PARAM>Qc bit columns."""
    for p in ["SWD", "DIF", "DIR", "LWD", "SWU", "LWU", "T2"]:
        df[f"{p}Qc"] = 0
    Sa, Mu0, SZA = df["Sa"].values, df["Mu0"].values, df["SZA"].values
    has = set(df.columns)

    def setf(col, mask, bit):
        q = f"{col}Qc"
        if q in df.columns:
            m = np.asarray(mask, dtype=bool)
            df.loc[m, q] = df.loc[m, q].values.astype(int) | (1 << bit)

    if "SWD" in has:
        setf("SWD", df.SWD < -4, 0); setf("SWD", df.SWD > Sa * 1.5 * Mu0 ** 1.2 + 100, 1)
    if "DIF" in has:
        setf("DIF", df.DIF < -4, 0); setf("DIF", df.DIF > Sa * 0.95 * Mu0 ** 1.2 + 50, 1)
    if "DIR" in has:
        setf("DIR", df.DIR < -4, 0); setf("DIR", df.DIR > Sa, 1)
    if "SWU" in has:
        setf("SWU", df.SWU < -4, 0); setf("SWU", df.SWU > Sa * 1.2 * Mu0 ** 1.2 + 50, 1)
    if "LWD" in has:
        setf("LWD", df.LWD < 40, 0); setf("LWD", df.LWD > 700, 1)
    if "LWU" in has:
        setf("LWU", df.LWU < 40, 0); setf("LWU", df.LWU > 900, 1)

    up = Mu0 > 0
    if "SWD" in has:
        setf("SWD", up & (df.SWD < -2), 2); setf("SWD", up & (df.SWD > Sa * 1.2 * Mu0 ** 1.2 + 50), 3)
    if "DIF" in has:
        setf("DIF", up & (df.DIF < -2), 2); setf("DIF", up & (df.DIF > Sa * 0.75 * Mu0 ** 1.2 + 30), 3)
    if "DIR" in has:
        setf("DIR", up & (df.DIR < -2), 2); setf("DIR", up & (df.DIR > Sa * 0.95 * Mu0 ** 0.2 + 10), 3)
    if "SWU" in has:
        setf("SWU", up & (df.SWU < -2), 2); setf("SWU", up & (df.SWU > Sa * 1.2 * Mu0 ** 1.2 + 50), 3)
    if "LWD" in has:
        setf("LWD", df.LWD < 60, 2); setf("LWD", df.LWD > 500, 3)
    if "LWU" in has:
        setf("LWU", df.LWU < 60, 2); setf("LWU", df.LWU > 700, 3)

    if {"SWD", "SumSW"} <= has:
        r = df.SWD / df.SumSW
        a = (SZA < 75) & (df.SumSW > 50)
        b = (SZA >= 75) & (SZA < 93) & (df.SumSW > 50)
        for mask, lo, hi in ((a, 0.92, 1.08), (b, 0.75, 1.15)):
            setf("SWD", mask & (r < lo), 4); setf("DIR", mask & (r < lo), 5); setf("DIF", mask & (r < lo), 5)
            setf("SWD", mask & (r > hi), 5); setf("DIR", mask & (r > hi), 4); setf("DIF", mask & (r > hi), 4)
    if {"DIF", "SWD"} <= has:
        dr = df.DIF / df.SWD
        c = (SZA < 75) & (df.SWD > 50)
        d = (SZA >= 75) & (SZA < 93) & (df.SWD > 50)
        setf("DIF", c & (dr >= 1.05), 5); setf("SWD", c & (dr >= 1.05), 4)
        setf("DIF", d & (dr >= 1.10), 5); setf("SWD", d & (dr >= 1.10), 4)
    if "SWU" in has and {"DIF", "DIR", "SumSW"} <= has:
        clean = (df.DIFQc == 0) & (df.DIRQc == 0) & (df.SumSW > 50) & df.SumSW.notna()
        setf("SWU", clean & (df.SWU > df.SumSW), 5)
        setf("DIF", clean & (df.SWU > df.SumSW), 4); setf("DIR", clean & (df.SWU > df.SumSW), 4)
    elif "SWU" in has and "SWD" in has:
        clean = (df.SWDQc == 0) & (df.SWD > 50)
        setf("SWU", clean & (df.SWU > df.SWD), 5); setf("SWD", clean & (df.SWU > df.SWD), 4)
    if {"LWD", "T2"} <= has:
        T = df.T2 + 273.15; ok = df.T2Qc == 0
        setf("LWD", ok & (df.LWD <= 0.4 * SIGMA * T ** 4), 4); setf("T2", ok & (df.LWD <= 0.4 * SIGMA * T ** 4), 5)
        setf("LWD", ok & (df.LWD >= SIGMA * T ** 4 + 25), 5); setf("T2", ok & (df.LWD >= SIGMA * T ** 4 + 25), 4)
    if {"LWU", "T2"} <= has:
        T = df.T2 + 273.15; ok = df.T2Qc == 0
        setf("LWU", ok & (df.LWU <= SIGMA * (T - 15) ** 4), 4); setf("T2", ok & (df.LWU <= SIGMA * (T - 15) ** 4), 5)
        setf("LWU", ok & (df.LWU >= SIGMA * (T + 25) ** 4), 5); setf("T2", ok & (df.LWU >= SIGMA * (T + 25) ** 4), 4)
    if {"LWD", "LWU"} <= has:
        setf("LWD", df.LWD >= df.LWU + 25, 5); setf("LWU", df.LWD >= df.LWU + 25, 4)
        setf("LWD", df.LWD <= df.LWU - 300, 4); setf("LWU", df.LWD <= df.LWU - 300, 5)
    return df


def flag_summary(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for q in [c for c in df.columns if c.endswith("Qc")]:
        v = df[q].fillna(0).astype(int).values
        row = {"param": q[:-2], "n": len(v), "any": int((v != 0).sum())}
        for bit, name in FLAG_NAMES.items():
            row[name] = int(((v >> bit) & 1).sum())
        rows.append(row)
    return pd.DataFrame(rows)
