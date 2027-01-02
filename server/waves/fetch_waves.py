"""
Erzeugt die Seegangsdatei für die App (data/remote/waves/WaveRepository.kt).

Quelle: DWD, Küsten-Wellenmodell CWAM (Nord- und Ostsee), Open Data, GRIB2,
        ≈ 1 km Raster, stündlich bis +78 h, Läufe 00 und 12 UTC.
        https://opendata.dwd.de/weather/maritime/wave_models/cwam/grib/HH/<var>/
        swh  – signifikante Wellenhöhe (Windsee + Dünung), m
        shts – signifikante Höhe der Dünung (gesamt), m
        mdts – mittlere Richtung der Dünung, Grad (woher sie kommt)

Ausgabe: Ausschnitt deutsche Nord- und Ostseeküste (Ems bis Usedom), jeder 3. Gitterpunkt (≈ 3 km), 3-h-Schritte bis +78 h (#807).
         Höhen in dm (Ganzzahl), Richtung in Grad, null = Land.
         Reihenfolge [Zeit][Breite][Länge].

Aufruf:  python fetch_waves.py out/waves.json
"""
import bz2
import datetime as dt
import json
import re
import sys
import tempfile
import urllib.request

LAT_MIN, LAT_MAX = 53.15, 55.15   # Weser bis Sylt, Ostsee bis Fehmarnbelt/Arkona
LON_MIN, LON_MAX = 6.40, 14.60    # Ems bis Usedom (CWAM reicht bis 14,9° O)
STEP_GRID = 3          # jeder 3. Punkt
STEP_HOURS = 3
HOURS_AHEAD = 78       # so weit reicht jeder Lauf
BASE = "https://opendata.dwd.de/weather/maritime/wave_models/cwam/grib/"
VARS = {"swh": "SWH", "shts": "SHTS", "mdts": "MDTS"}


def latest_run(base=BASE, model="CWAM", variables=VARS):
    """Jüngster Lauf, für den alle Variablen bis HOURS_AHEAD vorliegen (auch für fetch_waves_eu.py)"""
    best = None
    for hh in ("00", "12"):
        lists = {tag: urllib.request.urlopen(f"{base}{hh}/{var}/", timeout=60).read().decode() for var, tag in variables.items()}
        for run in set(re.findall(model + r"_SWH_(\d{10})_\d{3}\.grib2\.bz2", lists["SWH"])):
            if all(f"{model}_{tag}_{run}_{HOURS_AHEAD:03d}" in text for tag, text in lists.items()) and (best is None or run > best[0]):
                best = (run, hh)
    if best is None:
        raise RuntimeError(f"kein vollständiger {model}-Lauf gefunden")
    return best


def read_field(url):
    import eccodes
    raw = bz2.decompress(urllib.request.urlopen(url, timeout=120).read())
    with tempfile.NamedTemporaryFile(suffix=".grib2") as tmp:
        tmp.write(raw)
        tmp.flush()
        with open(tmp.name, "rb") as f:
            h = eccodes.codes_grib_new_from_file(f)
            g = {k: eccodes.codes_get(h, k) for k in (
                "Ni", "Nj", "latitudeOfFirstGridPointInDegrees", "longitudeOfFirstGridPointInDegrees",
                "iDirectionIncrementInDegrees", "jDirectionIncrementInDegrees", "missingValue")}
            values = eccodes.codes_get_values(h)
            eccodes.codes_release(h)
    return g, values


def main(out_path):
    run, hh = latest_run()
    run_time = dt.datetime.strptime(run, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    now = dt.datetime.now(dt.timezone.utc)
    first = max(0, int((now - run_time).total_seconds() // 3600) // STEP_HOURS * STEP_HOURS - STEP_HOURS)

    grid, rows, cols, times = None, None, None, []
    data = {k: [] for k in VARS}
    for step in range(first, HOURS_AHEAD + 1, STEP_HOURS):
        for var, tag in VARS.items():
            g, values = read_field(f"{BASE}{hh}/{var}/CWAM_{tag}_{run}_{step:03d}.grib2.bz2")
            if grid is None:
                grid = g
                lat0, lon0 = g["latitudeOfFirstGridPointInDegrees"], g["longitudeOfFirstGridPointInDegrees"]
                dlat, dlon = -g["jDirectionIncrementInDegrees"], g["iDirectionIncrementInDegrees"]  # Nord → Süd
                rows = [j for j in range(g["Nj"]) if LAT_MIN <= lat0 + j * dlat <= LAT_MAX][::-STEP_GRID]
                cols = [i for i in range(g["Ni"]) if LON_MIN <= lon0 + i * dlon <= LON_MAX][::STEP_GRID]
            ni, miss = grid["Ni"], grid["missingValue"]
            field = []
            for j in rows:              # Süd → Nord
                row = []
                for i in cols:
                    v = values[j * ni + i]
                    if v >= miss or v != v:
                        row.append(None)
                    elif var == "mdts":
                        row.append(int(round(v)) % 360)
                    else:
                        row.append(int(round(v * 10)))
                field.append(row)
            data[var].append(field)
        times.append((run_time + dt.timedelta(hours=step)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    lat0, lon0 = grid["latitudeOfFirstGridPointInDegrees"], grid["longitudeOfFirstGridPointInDegrees"]
    dlat, dlon = grid["jDirectionIncrementInDegrees"], grid["iDirectionIncrementInDegrees"]
    payload = {
        "source": "DWD CWAM",
        "run": run_time.strftime("%Y-%m-%dT%H:%MZ"),
        "lat0": round(lat0 - rows[0] * dlat, 6), "dlat": round(dlat * STEP_GRID, 6), "nlat": len(rows),
        "lon0": round(lon0 + cols[0] * dlon, 6), "dlon": round(dlon * STEP_GRID, 6), "nlon": len(cols),
        "times": times,
        "swh": data["swh"], "swell": data["shts"], "swellDir": data["mdts"],
    }
    with open(out_path, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    print(f"{out_path}: CWAM {payload['run']}, {len(times)} Zeitpunkte, {len(rows)}×{len(cols)} Punkte")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "waves.json")
