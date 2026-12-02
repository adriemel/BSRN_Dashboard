"""Vendored from adriemel/BSRN_Dashboard tools/qc-graphs/bsrn_qc.py (STATION_NAMES + parse_dat_file).
Parses BSRN station-to-archive .dat files. Kept verbatim; update from upstream rather than editing."""
import datetime as dt
from pathlib import Path
from collections import OrderedDict
import numpy as np
import pandas as pd
STATION_NAMES = {
    "ABS": "Abashiri",
    "ALE": "Alert",
    "ASP": "Alice Springs",
    "BAR": "Barrow",
    "BER": "Bermuda",
    "BIL": "Billings",
    "BON": "Bondville",
    "BOS": "Boulder, SURFRAD",
    "BOU": "Boulder",
    "BRB": "Brasilia",
    "BUD": "Budapest",
    "CAB": "Cabauw",
    "CAM": "Camborne",
    "CAP": "Cape Baranova",
    "CAR": "Carpentras",
    "CLH": "Chesapeake Light",
    "CNR": "Cener",
    "COC": "Cocos Island",
    "DAA": "De Aar",
    "DAR": "Darwin",
    "DOM": "Concordia Station",
    "DRA": "Desert Rock",
    "DWN": "Darwin Met Office",
    "E13": "Southern Great Plains",
    "ENA": "Eastern North Atlantic",
    "EUR": "Eureka",
    "FLO": "Florianopolis",
    "FPE": "Fort Peck",
    "FUA": "Fukuoka",
    "GAN": "Gandhinagar",
    "GCR": "Goodwin Creek",
    "GIM": "Granite Island",
    "GOB": "Gobabeb",
    "GUR": "Gurgaon",
    "GVN": "Neumayer Station",
    "HOW": "Howrah",
    "ILO": "Ilorin",
    "INO": "Magurele",
    "ISH": "Ishigakijima",
    "IZA": "Izana",
    "KWA": "Kwajalein",
    "LAU": "Lauder",
    "LER": "Lerwick",
    "LIN": "Lindenberg",
    "LMP": "Lampedusa",
    "LRC": "Langley Research Center",
    "LYU": "Lanyu Island",
    "MAN": "Momote",
    "MNM": "Minamitorishima",
    "NAU": "Nauru Island",
    "NEW": "Newcastle",
    "NYA": "Ny-Ålesund",
    "OHY": "Observatory of Huancayo",
    "PAL": "Palaiseau",
    "PAR": "Paramaribo",
    "PAY": "Payerne",
    "PSU": "Rock Springs",
    "PTR": "Petrolina",
    "QIQ": "Qiqihar",
    "REG": "Regina",
    "RLM": "Rolim de Moura",
    "RUN": "Reunion Island, University",
    "SAP": "Sapporo",
    "SBO": "Sede Boqer",
    "SEL": "Selegua",
    "SMS": "São Martinho da Serra",
    "SON": "Sonnblick",
    "SOV": "Solar Village",
    "SPO": "South Pole",
    "SXF": "Sioux Falls",
    "SYO": "Syowa",
    "TAM": "Tamanrasset",
    "TAT": "Tateno",
    "TIK": "Tiksi",
    "TIR": "Tiruvallur",
    "TOR": "Toravere",
    "XIA": "Xianghe",
    "YUS": "Yushan",
}


def _load_station_names_from_bsrn_ids():
    ids_file = Path(__file__).resolve().parents[2] / "tools" / "create-importfiles" / "BSRN_IDs.txt"
    if not ids_file.exists():
        return {}
    names = {}
    in_station_section = False
    header_seen = False
    for raw_line in ids_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_station_section = line.lower() == "[station]"
            header_seen = False
            continue
        if not in_station_section:
            continue
        if not header_seen:
            header_seen = True
            continue
        parts = raw_line.split("\t")
        if len(parts) >= 3 and parts[0].strip().isdigit():
            names[parts[1].strip().upper()] = parts[2].strip()
    return names


STATION_NAMES.update(_load_station_names_from_bsrn_ids())


def parse_dat_file(filepath):
    """
    Parse a BSRN station-to-archive .dat file.

    Returns:
        df: pandas DataFrame with datetime index and columns for all measurements
        metadata: dict with station info (name, lat, lon, elevation, month, year, etc.)
    """
    filepath = Path(filepath)
    with open(filepath, "r", errors="ignore") as f:
        lines = f.readlines()

    # --- Extract 3-letter station code from filename ---
    stem = filepath.stem  # e.g. "cab0425"
    station_code = stem[:3].upper()
    station_name = STATION_NAMES.get(station_code, station_code)

    # --- Find all block positions ---
    blocks = {}
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("*C") or stripped.startswith("*U"):
            blocks[stripped] = i

    # --- Parse *C0001 or *U0001: station number, month, year ---
    month, year = None, None
    block_0001 = "*C0001" if "*C0001" in blocks else ("*U0001" if "*U0001" in blocks else None)
    if block_0001:
        idx = blocks[block_0001] + 1
        parts = lines[idx].split()
        if len(parts) >= 3:
            # Format: station_number month year version
            month = int(parts[1])
            year = int(parts[2])

    # --- Parse *U0004 or *C0004: lat, lon, elevation ---
    # BSRN encodes coordinates as: stored_lat = lat + 90, stored_lon = lon + 180
    # (to avoid negative values). We decode back.
    lat, lon, elevation = np.nan, np.nan, 0
    block_0004 = "*U0004" if "*U0004" in blocks else ("*C0004" if "*C0004" in blocks else None)
    if block_0004:
        idx = blocks[block_0004]
        for j in range(idx + 1, min(idx + 20, len(lines))):
            parts = lines[j].split()
            try:
                if len(parts) >= 3:
                    # Skip separator lines: standard is "-1 -1 -1" but some stations
                    # use "1 0 0" or other integer-only variants between PI entries.
                    # The real coordinate line always contains decimal values.
                    if all(p.lstrip('-').isdigit() for p in parts):
                        continue
                    # Skip phone number lines — they start with '+' (e.g. "+81 29 851 4424")
                    # and would be misread as coordinates (e.g. Japan country code +81 → v0=81
                    # falls within the valid 0–180 range).
                    if parts[0].startswith('+'):
                        continue
                    v0, v1, v2 = float(parts[0]), float(parts[1]), float(parts[2])
                    # Encoded lat is 0-180 (=lat+90), encoded lon is 0-360 (=lon+180)
                    if 0 <= v0 <= 180 and 0 <= v1 <= 360:
                        lat = v0 - 90.0
                        lon = v1 - 180.0
                        elevation = v2
                        break
            except (ValueError, IndexError):
                continue

    # --- Parse *U0002 or *C0002: PI info ---
    pi_name = ""
    block_0002 = "*U0002" if "*U0002" in blocks else ("*C0002" if "*C0002" in blocks else None)
    if block_0002:
        idx = blocks[block_0002]
        # PI name is typically 2 lines after the block marker (skipping -1 -1 -1 line)
        for j in range(idx + 1, min(idx + 5, len(lines))):
            line = lines[j].strip()
            # Skip separator lines: standard is "-1 -1 -1" but some stations use
            # "1 0 0" or other small-integer variants to separate PI entries.
            if line and not all(p.lstrip('-').isdigit() for p in line.split()):
                # BSRN format: Name is everything before the phone number
                # Phone numbers typically start with + or are at the end
                # We'll take everything before a phone-like pattern (starts with + or all digits with -)
                parts = line.split()
                # Find where the phone number starts (usually a sequence starting with + or digit)
                name_parts = []
                for part in parts:
                    # Stop when we hit something that looks like a phone number
                    if part.startswith('+') or (part.replace('-', '').replace(' ', '').isdigit() and len(part) > 5):
                        break
                    name_parts.append(part)
                pi_name = ' '.join(name_parts).strip()
                break

    # --- Parse *U0003 or *C0003: @LR4000_CONST directives ---
    lr4000_constants = {}  # {wrmcid: [{sens, k0, k1, k2, k3, f0}, ...]}
    block_0003 = "*U0003" if "*U0003" in blocks else ("*C0003" if "*C0003" in blocks else None)
    if block_0003:
        idx = blocks[block_0003]
        # Scan through LR0003 looking for @LR4000_CONST lines
        for j in range(idx + 1, min(idx + 200, len(lines))):  # Check up to 200 lines
            line = lines[j].strip()
            if line.startswith("*"):
                break  # Next block started
            if line.startswith("@LR4000CONST"):
                # Format: @LR4000CONST, serial, wrmcid, cert, sens, k0, k1, k2, k3, f0
                # Some files use an & line-continuation: the numerical values (sens..f0)
                # appear on the *next* line rather than on the same line.
                # e.g.:  @LR4000CONST,33974F3,39040,CAL_XXX,&    |
                #                    3.5, 0.00000, 0.00000, 1.00310, 7.47000, 0.00000 |
                raw = line.rstrip().rstrip('|').rstrip()
                if raw.endswith('&'):
                    # Strip trailing & (and any separator chars) then grab continuation
                    header = raw[:-1].rstrip(', ')
                    for k in range(j + 1, min(j + 5, len(lines))):
                        cont = lines[k].strip().rstrip('|').strip()
                        if cont and not cont.startswith('*'):
                            raw = header + ',' + cont
                            break
                parts = [p.strip() for p in raw.split(',')]
                if len(parts) >= 10:
                    try:
                        wrmcid = int(parts[2])
                        sens = float(parts[4]) if parts[4] != "ND" else 1.0
                        k0 = float(parts[5]) if parts[5] != "ND" else 0.0
                        k1 = float(parts[6]) if parts[6] != "ND" else 0.0
                        k2 = float(parts[7]) if parts[7] != "ND" else 1.0
                        k3 = float(parts[8]) if parts[8] != "ND" else 0.0
                        f0 = float(parts[9]) if parts[9] != "ND" else 0.0
                        
                        # Store constants - multiple entries per wrmcid for instrument changes
                        if wrmcid not in lr4000_constants:
                            lr4000_constants[wrmcid] = []
                        lr4000_constants[wrmcid].append({
                            'sens': sens, 'k0': k0, 'k1': k1, 'k2': k2, 'k3': k3, 'f0': f0
                        })
                    except (ValueError, IndexError):
                        continue

    # --- Parse *C0009 or *U0009: Instrument assignments ---
    # LR0009 tells us which instrument (wrmcid) was used for each radiation component
    # Format: day, hour, minute, rad_quantity_id, wrmcid, ...
    # rad_quantity 5 = LWD (downwelling longwave), 132 = LWU (upwelling longwave)
    instrument_assignments = {}  # {rad_quantity: [(start_minute_of_month, wrmcid), ...]}
    block_0009 = "*C0009" if "*C0009" in blocks else ("*U0009" if "*U0009" in blocks else None)
    if block_0009:
        idx = blocks[block_0009]
        for j in range(idx + 1, min(idx + 50, len(lines))):
            line = lines[j].strip()
            if line.startswith("*"):
                break
            parts = line.split()
            if len(parts) >= 5:
                try:
                    day_start = int(parts[0])
                    hour_start = int(parts[1])
                    min_start = int(parts[2])
                    rad_quantity = int(parts[3])
                    wrmcid = int(parts[4])
                    
                    # Calculate minute of month (day starts at 1)
                    if day_start == -1:
                        minute_of_month = 0  # Instrument active from start
                    else:
                        minute_of_month = (day_start - 1) * 1440 + hour_start * 60 + min_start
                    
                    if rad_quantity not in instrument_assignments:
                        instrument_assignments[rad_quantity] = []
                    instrument_assignments[rad_quantity].append((minute_of_month, wrmcid))
                except (ValueError, IndexError):
                    continue

    metadata = {
        "station_code": station_code,
        "station_name": station_name,
        "latitude": lat,
        "longitude": lon,
        "elevation": elevation,
        "month": month,
        "year": year,
        "pi_name": pi_name,
        "filename": filepath.name,
        "lr4000_constants": lr4000_constants,
        "instrument_assignments": instrument_assignments,
    }

    # --- Parse *C0100 or *U0100: basic (downward) measurements ---
    # Format: 2 lines per record
    #   Line 1: day  minute  SWD  SWD_sd  SWD_min  SWD_max  DIR  DIR_sd  DIR_min  DIR_max
    #   Line 2: DIF  DIF_sd  DIF_min  DIF_max  LWD  LWD_sd  LWD_min  LWD_max  T2  RH  P
    c0100_data = []
    block_0100 = "*C0100" if "*C0100" in blocks else ("*U0100" if "*U0100" in blocks else None)
    if block_0100:
        start = blocks[block_0100] + 1
        # Find end of block (next * marker or end of file)
        end = len(lines)
        for i in range(start, len(lines)):
            if lines[i].strip().startswith("*"):
                end = i
                break

        i = start
        while i + 1 < end:
            line1 = lines[i].strip()
            line2 = lines[i + 1].strip()
            if not line1 or line1.startswith("*"):
                i += 1
                continue

            p1 = line1.split()
            p2 = line2.split()

            try:
                day = int(p1[0])
                minute = int(p1[1])
                swd = float(p1[2])
                dir_val = float(p1[6])  # DIR is at position 6
                dif = float(p2[0])      # DIF is first on line 2
                lwd = float(p2[4])      # LWD at position 4 on line 2
                t2 = float(p2[8])       # T2 at position 8
                rh = float(p2[9])       # RH at position 9
                pres = float(p2[10])    # Pressure at position 10

                c0100_data.append({
                    "day": day, "minute": minute,
                    "SWD": swd, "DIR": dir_val, "DIF": dif,
                    "LWD": lwd, "T2": t2, "RH": rh, "P": pres,
                })
            except (ValueError, IndexError):
                pass  # skip malformed records

            i += 2

    # --- Parse *C0300 or *U0300: upward measurements ---
    # Format: 1 line per record
    #   day  minute  SWU  SWU_sd  SWU_min  SWU_max  LWU  LWU_sd  LWU_min  LWU_max  [more...]
    c0300_data = {}
    block_0300 = "*C0300" if "*C0300" in blocks else ("*U0300" if "*U0300" in blocks else None)
    has_upward = block_0300 is not None
    if has_upward:
        start = blocks[block_0300] + 1
        end = len(lines)
        for i in range(start, len(lines)):
            if lines[i].strip().startswith("*"):
                end = i
                break

        for i in range(start, end):
            line = lines[i].strip()
            if not line or line.startswith("*"):
                continue
            p = line.split()
            try:
                day = int(p[0])
                minute = int(p[1])
                swu = float(p[2])
                lwu = float(p[6])
                c0300_data[(day, minute)] = {"SWU": swu, "LWU": lwu}
            except (ValueError, IndexError):
                continue

    # --- Parse *C4000 or *U4000: LR4000 pyrgeometer dome/body temperatures ---
    # Format: 1 line per record
    #   day  minute  td1_down td2_down td3_down tb_down Uemf_down td1_up td2_up td3_up tb_up Uemf_up
    c4000_data = {}
    block_4000 = "*C4000" if "*C4000" in blocks else ("*U4000" if "*U4000" in blocks else None)
    has_lr4000 = block_4000 is not None
    if has_lr4000:
        start = blocks[block_4000] + 1
        end = len(lines)
        for i in range(start, len(lines)):
            if lines[i].strip().startswith("*"):
                end = i
                break

        for i in range(start, end):
            line = lines[i].strip()
            if not line or line.startswith("*"):
                continue
            p = line.split()
            try:
                day = int(p[0])
                minute = int(p[1])
                # Downwelling: td1, td2, td3, tb, Uemf (positions 2-6)
                td_down = [float(p[2]), float(p[3]), float(p[4])]
                tb_down = float(p[5])
                uemf_down = float(p[6])
                # Upwelling: td1, td2, td3, tb, Uemf (positions 7-11) - if available
                td_up = None
                tb_up = None
                uemf_up = None
                if len(p) >= 12:
                    td_up = [float(p[7]), float(p[8]), float(p[9])]
                    tb_up = float(p[10])
                    uemf_up = float(p[11])
                
                c4000_data[(day, minute)] = {
                    "td_down": td_down, "tb_down": tb_down, "uemf_down": uemf_down,
                    "td_up": td_up, "tb_up": tb_up, "uemf_up": uemf_up
                }
            except (ValueError, IndexError):
                continue

    # --- Build DataFrame ---
    if not c0100_data:
        raise ValueError(f"No *C0100 or *U0100 data block found in {filepath.name}")

    df = pd.DataFrame(c0100_data)

    # Build datetime from year, month, day, minute
    if year is None or month is None:
        raise ValueError(f"Could not determine year/month from {filepath.name}. "
                        f"No *C0001 or *U0001 block found with valid year/month data.")

    df["datetime"] = df.apply(
        lambda r: dt.datetime(year, month, int(r["day"]))
        + dt.timedelta(minutes=int(r["minute"])),
        axis=1,
    )
    df = df.set_index("datetime").drop(columns=["day", "minute"])

    # Merge upward data if present
    if has_upward and c0300_data:
        # Build a matching datetime series for C0300
        swu_vals = []
        lwu_vals = []
        for idx_dt in df.index:
            day = idx_dt.day
            minute = idx_dt.hour * 60 + idx_dt.minute
            key = (day, minute)
            if key in c0300_data:
                swu_vals.append(c0300_data[key]["SWU"])
                lwu_vals.append(c0300_data[key]["LWU"])
            else:
                swu_vals.append(np.nan)
                lwu_vals.append(np.nan)
        df["SWU"] = swu_vals
        df["LWU"] = lwu_vals

    # Replace BSRN missing-value sentinels with NaN
    # IMPORTANT: small negative values (e.g. -1, -2, -3 W/m²) are legitimate
    # nighttime readings (instrument thermal offsets), NOT missing data.
    # Only the -999 / -999.0 sentinel indicates a truly missing minute.
    # For T2/RH the sentinel is -99.9, for pressure -999.
    for col in ["SWD", "DIR", "DIF", "LWD", "SWU", "LWU"]:
        if col in df.columns:
            df.loc[df[col] <= -999, col] = np.nan
    # Also mark corresponding _sd/_min/_max as NaN when the main value is missing
    for base in ["SWD", "DIR", "DIF", "LWD", "SWU", "LWU"]:
        if base in df.columns:
            missing_mask = df[base].isna()
            for suffix in ["_sd", "_min", "_max"]:
                scol = base + suffix
                if scol in df.columns:
                    df.loc[missing_mask, scol] = np.nan
    if "T2" in df.columns:
        df.loc[df["T2"] <= -99, "T2"] = np.nan
    if "RH" in df.columns:
        df.loc[df["RH"] <= -99, "RH"] = np.nan
    if "P" in df.columns:
        df.loc[df["P"] <= -999, "P"] = np.nan

    metadata["has_upward"] = has_upward
    metadata["has_lr4000"] = has_lr4000
    metadata["n_records"] = len(df)

    # Merge LR4000 data if present
    if has_lr4000 and c4000_data:
        # Add LR4000 columns to dataframe
        td1_down_vals, td2_down_vals, td3_down_vals = [], [], []
        tb_down_vals, uemf_down_vals = [], []
        
        for idx_dt in df.index:
            day = idx_dt.day
            minute = idx_dt.hour * 60 + idx_dt.minute
            key = (day, minute)
            if key in c4000_data:
                td_down = c4000_data[key]["td_down"]
                td1_down_vals.append(td_down[0])
                td2_down_vals.append(td_down[1])
                td3_down_vals.append(td_down[2])
                tb_down_vals.append(c4000_data[key]["tb_down"])
                uemf_down_vals.append(c4000_data[key]["uemf_down"])
            else:
                td1_down_vals.append(np.nan)
                td2_down_vals.append(np.nan)
                td3_down_vals.append(np.nan)
                tb_down_vals.append(np.nan)
                uemf_down_vals.append(np.nan)
        
        df["td1_down"] = td1_down_vals
        df["td2_down"] = td2_down_vals
        df["td3_down"] = td3_down_vals
        df["tb_down"] = tb_down_vals
        df["uemf_down"] = uemf_down_vals
        
        # Clean LR4000 missing values (-999, -99.9)
        for col in ["td1_down", "td2_down", "td3_down"]:
            df.loc[df[col] <= -99, col] = np.nan
        for col in ["tb_down", "uemf_down"]:
            df.loc[df[col] <= -999, col] = np.nan

    return df, metadata


