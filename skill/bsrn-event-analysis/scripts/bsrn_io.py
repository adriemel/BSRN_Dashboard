"""BSRN data access for event analysis.

Unified output: pandas DataFrame, UTC DatetimeIndex (1-min), columns
  SWD DIR DIF LWD SWU LWU  (+ _sd _min _max where available)
  T2 RH P
Sources (auto-detected): PANGAEA textfile (.tab), BSRN_Dashboard CSV exports
(*_LR0100_*.csv, *_LR0300_*.csv), station-to-archive .dat(.gz).
"""
from __future__ import annotations

import gzip
import io
import json
import re
import shutil
import sys
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

SKILL_DIR = Path(__file__).resolve().parents[1]
STATIONS_SNAPSHOT = SKILL_DIR / "assets" / "bsrn_stations.tab"
STATIONS_URL = "https://dataportals.pangaea.de/bsrn/stations?format=textfile"
SEARCH_URL = "https://www.pangaea.de/advanced/search.php"
CACHE = Path("/home/claude/bsrn_cache")
UA = {"User-Agent": "bsrn-event-analysis/1.0 (PANGAEA curation)"}

RAD = ["SWD", "DIR", "DIF", "LWD", "SWU", "LWU", "NET"]


# ---------------------------------------------------------------- utilities
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _get(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---------------------------------------------------------------- stations
def load_stations(refresh: bool = False) -> pd.DataFrame:
    """Station table (code, name, lat, lon, elev, comment...). Live fetch with snapshot fallback."""
    raw = None
    if refresh:
        try:
            raw = _get(STATIONS_URL, timeout=30)  # skill dir may be read-only: do not write back
        except Exception as exc:  # network or permission problem: fall back
            print(f"[stations] live fetch failed ({exc}); using snapshot", file=sys.stderr)
            raw = None
    if raw is None:
        raw = STATIONS_SNAPSHOT.read_bytes()
    df = pd.read_csv(io.BytesIO(raw), sep="\t", dtype=str)
    df = df.rename(columns={"Event label": "code", "Event, optional label": "name",
                            "Latitude": "lat", "Longitude": "lon", "Elevation": "elev",
                            "Location": "location", "Comment": "comment",
                            "Date/Time start": "start", "Date/Time end": "end",
                            "Station info": "info", "URI of event": "uri"})
    for c in ("lat", "lon", "elev"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["horizon_doi"] = df["comment"].str.extract(r"Horizon:\s*(doi:\S+?)(?:;|$)", expand=False)
    df["scientist"] = df["comment"].str.extract(r"Station scientist:\s*([^;]+)", expand=False)
    df["surface"] = df["comment"].str.extract(r"Surface type:\s*([^;]+)", expand=False)
    df["topography"] = df["comment"].str.extract(r"Topography type:\s*([^;]+)", expand=False)
    return df


def station(code_or_name: str, refresh: bool = False) -> dict:
    df = load_stations(refresh)
    q = _norm(code_or_name)
    hit = df[df["code"].str.lower() == q]
    if hit.empty:
        hit = df[df["name"].map(_norm).str.contains(q, regex=False) | df["location"].fillna("").map(_norm).str.contains(q, regex=False)]
    if hit.empty:
        raise KeyError(f"No BSRN station matches '{code_or_name}'")
    if len(hit) > 1:
        raise KeyError(f"Ambiguous station '{code_or_name}': {', '.join(hit['code'] + ' ' + hit['name'])}")
    return hit.iloc[0].to_dict()


# ---------------------------------------------------------------- PANGAEA
def title_matches_station(title: str, name: str, ym: str) -> bool:
    """PANGAEA titles use a short station name ('... at station Selegua (2026-07)', '... at Concordia Station
    (2022-03)'), the station table a long one ('Selegua, Mexico Solarimetric Station', 'Concordia Station, Dome C').
    Match if the title's station part equals the full name, the part before the first comma, or vice versa."""
    m = re.search(r"\b(?:at|from)\s+(?:station\s+)?(.+?)\s*\(" + re.escape(ym) + r"\)", title, re.I)
    if not m:
        return False
    t = _norm(m.group(1))
    names = {_norm(name), _norm(name.split(",")[0])}
    return any(t == n or (n and (t.startswith(n + " ") or n.startswith(t + " "))) for n in names if n)


def search_pangaea(st: dict, year: int, month: int, count: int = 30) -> list[dict]:
    """All PANGAEA datasets of a station for one month: [{doi, title, kind}]."""
    ym = f"{year:04d}-{month:02d}"
    out = []
    for q in (f"{st['name']} {ym}", f"station {st['code']} {ym}"):
        url = SEARCH_URL + "?" + urllib.parse.urlencode({"q": q, "count": count})
        try:
            res = json.loads(_get(url, 60))
        except Exception as exc:
            print(f"[pangaea] search failed for '{q}': {exc}", file=sys.stderr)
            continue
        for r in res.get("results", []):
            m = re.search(r"</strong>\s*(.*?)</a>", r["html"], re.S)
            title = re.sub(r"<.*?>", "", m.group(1)).strip() if m else ""
            if f"({ym})" in title and title_matches_station(title, st["name"], ym):
                out.append({"doi": r["URI"].replace("doi:", ""), "title": title})
        if out:
            break
    seen, uniq = set(), []
    for d in out:
        if d["doi"] not in seen:
            seen.add(d["doi"]); uniq.append(d)
    for d in uniq:
        t = d["title"].lower()
        d["kind"] = ("radiation" if re.search(r"basic (and other )?measurements of radiation", t) else
                     "synop" if "synoptical" in t else "radiosonde" if "radiosonde" in t else
                     "ozone" if "ozone" in t else "uv" if "ultra-violet" in t else
                     "expanded" if "expanded" in t else "other")
    return uniq


def download_pangaea(doi: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / (doi.split("/")[-1].replace(".", "_") + ".tab")
    if p.exists() and p.stat().st_size > 0:
        return p
    url = f"https://doi.pangaea.de/{doi}?format=textfile"
    data = _get(url, 300)
    if data[:2] != b"/*":
        raise RuntimeError(f"Unexpected response for {doi} (login required or not a dataset?)")
    p.write_bytes(data)
    return p


# ---------------------------------------------------------------- loaders
_SHORT = {  # PANGAEA short headers
    "SWD": "SWD", "DIR": "DIR", "DIF": "DIF", "LWD": "LWD", "SWU": "SWU", "LWU": "LWU", "NET": "NET",
    "T2": "T2", "RH": "RH", "PoPoPoPo": "P",
}
_LONG = {  # BSRN_Dashboard export headers
    "Short-wave downward radiation": "SWD", "Direct normal radiation": "DIR",
    "Diffuse short-wave downward radiation": "DIF", "Long-wave downward radiation": "LWD",
    "Short-wave upward radiation": "SWU", "Long-wave upward radiation": "LWU",
    "Air temperature": "T2", "Relative humidity": "RH", "Atmospheric pressure": "P",
}
_STAT = {"standard deviation": "_sd", "std dev": "_sd", "minimum": "_min", "min": "_min",
         "maximum": "_max", "max": "_max"}


def _map_col(col: str) -> str | None:
    base = re.sub(r"\s*\[.*?\]\s*$", "", col).strip()
    if base in ("Date/Time",):
        return "time"
    for key, suf in _STAT.items():
        for sep in (", ", " "):
            if base.endswith(sep + key):
                stem = base[: -len(sep + key)]
                v = _SHORT.get(stem) or _LONG.get(stem)
                if v:
                    return v + suf
    return _SHORT.get(base) or _LONG.get(base)


def _finish(df: pd.DataFrame) -> pd.DataFrame:
    df = df.loc[:, [isinstance(c, str) for c in df.columns]]
    df["time"] = pd.to_datetime(df["time"])
    df = df.set_index("time").sort_index()
    df = df[~df.index.duplicated()]
    df = df.apply(pd.to_numeric, errors="coerce")
    full = pd.date_range(df.index.min().floor("D"), df.index.max().ceil("D") - pd.Timedelta("1min"), freq="1min")
    return df.reindex(full)


def load_pangaea_tab(path: Path) -> tuple[pd.DataFrame, dict]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    head, _, body = text.partition("*/\n")
    df = pd.read_csv(io.StringIO(body), sep="\t", dtype=str)
    df.columns = [_map_col(c) for c in df.columns]
    meta = {"source": "pangaea", "file": str(path)}
    m = re.search(r"Citation:\t(.*?)\n", head)
    meta["citation"] = m.group(1).strip().rstrip(",") if m else ""
    m = re.search(r"https://doi\.(?:org|pangaea\.de)/(10\.1594/PANGAEA\.\d+)", meta["citation"])
    meta["doi"] = m.group(1) if m else ""
    m = re.search(r"\nComment:\t(.*?)\n(?=\S)", head, re.S)
    meta["dataset_comment"] = m.group(1).strip() if m else ""
    meta["instruments"] = sorted(set(re.findall(r"METHOD/DEVICE: ([^*\n]+?)(?: \* |\n)", head)))
    return _finish(df), meta


def load_export_csvs(paths: list[Path]) -> tuple[pd.DataFrame, dict]:
    frames = []
    for p in paths:
        d = pd.read_csv(p, dtype=str)
        d.columns = [_map_col(c) for c in d.columns]
        d = _finish(d)
        frames.append(d)
    # Months are stacked and record types (LR0100, LR0300, ...) merged in one step: per timestamp and
    # column the first non-missing value wins. Robust to a month that lacks a column (e.g. DIR absent).
    df = pd.concat(frames).groupby(level=0).first().sort_index()
    return df, {"source": "csv-export", "file": ", ".join(map(str, paths)), "citation": "", "doi": ""}


def _dat_stats(lines: list[str], year: int, month: int) -> pd.DataFrame:
    """sd/min/max channels from LR0100 and LR0300 (the vendored QC parser keeps means only)."""
    def block(tag):
        for key in (f"*C{tag}", f"*U{tag}"):
            for i, l in enumerate(lines):
                if l.startswith(key):
                    j = i + 1
                    while j < len(lines) and not lines[j].startswith("*"):
                        j += 1
                    return lines[i + 1:j]
        return []
    rows = {}
    b = [l.split() for l in block("0100") if l.strip()]
    for p1, p2 in zip(b[0::2], b[1::2]):
        try:
            k = (int(p1[0]), int(p1[1]))
            v = list(map(float, p1[2:10] + p2[0:8]))
        except (ValueError, IndexError):
            continue
        r = rows.setdefault(k, {})
        for n, (name) in enumerate(("SWD", "DIR", "DIF", "LWD")):
            r[name + "_sd"], r[name + "_min"], r[name + "_max"] = v[4 * n + 1:4 * n + 4]
    for l in block("0300"):
        p = l.split()
        try:
            k = (int(p[0]), int(p[1])); v = list(map(float, p[2:10]))
        except (ValueError, IndexError):
            continue
        r = rows.setdefault(k, {})
        for n, name in enumerate(("SWU", "LWU")):
            r[name + "_sd"], r[name + "_min"], r[name + "_max"] = v[4 * n + 1:4 * n + 4]
    if not rows:
        return pd.DataFrame()
    idx = [pd.Timestamp(year, month, d) + pd.Timedelta(minutes=m) for d, m in rows]
    out = pd.DataFrame(list(rows.values()), index=idx).sort_index()
    return out.mask(out <= -99)


def load_dat(path: Path) -> tuple[pd.DataFrame, dict]:
    """Station-to-archive file. Means and metadata via the vendored BSRN_Dashboard parser, sd/min/max added here."""
    sys.path.insert(0, str(Path(__file__).parent / "vendor"))
    from bsrn_dat_parser import parse_dat_file  # noqa: E402
    p = Path(path)
    if p.suffix == ".gz":
        CACHE.mkdir(parents=True, exist_ok=True)
        q = CACHE / p.stem
        with gzip.open(p, "rb") as fi, open(q, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        p = q
    df, meta = parse_dat_file(p)
    df.index = pd.to_datetime(df.index)
    lines = p.read_text(errors="ignore").splitlines()
    stats = _dat_stats(lines, int(meta["year"]), int(meta["month"]))
    if len(stats):
        df = df.join(stats, how="left")
    full = pd.date_range(df.index.min().floor("D"), df.index.max().ceil("D") - pd.Timedelta("1min"), freq="1min")
    df = df.reindex(full)
    keep = {k: v for k, v in meta.items() if isinstance(v, (str, int, float))}
    return df, {"source": "dat", "file": str(path), "citation": "", "doi": "", **keep}


def load_any(paths: list[str | Path]) -> tuple[pd.DataFrame, dict]:
    paths = [Path(p) for p in paths]
    if all(p.suffix == ".csv" for p in paths):
        return load_export_csvs(paths)
    if len(paths) == 1 and (paths[0].suffix in (".dat", ".gz") or re.match(r"^[a-z]{3}\d{4}\.dat", paths[0].name)):
        return load_dat(paths[0])
    if len(paths) == 1:
        return load_pangaea_tab(paths[0])
    raise ValueError("Pass either CSV exports, one PANGAEA .tab, or one .dat file")


def get_month(code: str, year: int, month: int, files: list[str] | None = None) -> tuple[pd.DataFrame, dict, dict]:
    """Return (data, meta, station). Uses files if given, else PANGAEA."""
    st = station(code)
    if files:
        df, meta = load_any(files)
        meta["other_datasets"] = []
    else:
        hits = search_pangaea(st, year, month)
        rad = sorted((h for h in hits if h["kind"] == "radiation"), key=lambda h: "and other" not in h["title"].lower())
        if not rad:
            raise FileNotFoundError(
                f"No 'Basic (and other) measurements of radiation' dataset for {st['code']} {year}-{month:02d} on PANGAEA. "
                "Ask the user for the station-to-archive file or CSV exports.")
        df, meta = load_pangaea_tab(download_pangaea(rad[0]["doi"]))
        meta["other_datasets"] = [h for h in hits if h["kind"] != "radiation"]
    return df, meta, st


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Locate/download BSRN month data")
    ap.add_argument("station"); ap.add_argument("year", type=int); ap.add_argument("month", type=int)
    ap.add_argument("--refresh-stations", action="store_true")
    a = ap.parse_args()
    st = station(a.station, a.refresh_stations)
    print(json.dumps({k: (None if pd.isna(v) else v) for k, v in st.items()}, ensure_ascii=False, indent=1))
    for h in search_pangaea(st, a.year, a.month):
        print(h["kind"], h["doi"], h["title"])
