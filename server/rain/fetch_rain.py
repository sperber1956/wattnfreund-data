"""
Erzeugt das Regenfeld für die Regenkarte der App (data/weather/RainFieldRepository.kt).

Quelle: DWD, Regionalmodell ICON-EU, Open Data, GRIB2, natives Gitter auf 0,0625° umgerechnet, stündlich.
        https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/<VAR>/r/<Lauf>/s/ (natives Gitter, umgerechnet in ../common/icon_eu.py)
        tot_prec – Niederschlag seit Laufbeginn aufsummiert, kg/m² = mm

Ausgabe: ganze Nordsee wie das Windfeld (Ärmelkanal bis Ålesund, Schottland bis Kattegat), jeder 2. Gitterpunkt
         (0,125°), Niederschlag je 3 Stunden (Differenz der Summen) in Zehntel-mm, ab jetzt 48 h.
         times = Beginn des 3-h-Abschnitts; je Zeitpunkt eine flache Liste [Breite Süd → Nord][Länge West → Ost].

Aufruf:  python fetch_rain.py out/rain.json
"""
import datetime as dt
import json
import re
import sys
import os
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "common"))
from icon_eu import Regridder, field_url, latest_run  # noqa: E402

# #366: ganzes Fahrtgebiet Nord- und Ostsee (wie WeatherArea.REGION in der App)
LAT_MIN, LAT_MAX = 50.0, 66.0   # #397: bis Bottnischer Meerbusen; EWAM endet bei 66,0° N
LON_MIN, LON_MAX = -4.0, 30.0
STEP_GRID = 2
STEP_HOURS = 3
HOURS_AHEAD = 48




def main(out_path):
    now = dt.datetime.now(dt.timezone.utc)
    run, run_time = latest_run(now, "TOT_PREC", HOURS_AHEAD + STEP_HOURS)
    rg = Regridder(run, LAT_MIN, LAT_MAX, LON_MIN, LON_MAX)
    first = max(0, int((now - run_time).total_seconds() // 3600) // STEP_HOURS * STEP_HOURS)

    grid = rows = cols = None
    sums = {}
    for step in range(first, first + HOURS_AHEAD + STEP_HOURS + 1, STEP_HOURS):
        g, values = rg.read(field_url("TOT_PREC", run, step))
        if grid is None:
            grid = g
            lat0, lon0 = g["latitudeOfFirstGridPointInDegrees"], g["longitudeOfFirstGridPointInDegrees"]
            dlat = g["jDirectionIncrementInDegrees"] * (1 if g["jScansPositively"] else -1)
            dlon = g["iDirectionIncrementInDegrees"]
            lon0 = lon0 - 360 if lon0 > 180 else lon0
            lat_of = lambda j: lat0 + j * dlat
            rows = sorted((j for j in range(g["Nj"]) if LAT_MIN - 1e-6 <= lat_of(j) <= LAT_MAX + 1e-6), key=lat_of)[::STEP_GRID]
            cols = [i for i in range(g["Ni"]) if LON_MIN - 1e-6 <= lon0 + i * dlon <= LON_MAX + 1e-6][::STEP_GRID]
        ni = grid["Ni"]
        sums[step] = [values[j * ni + i] for j in rows for i in cols]

    times, data = [], []
    steps = sorted(sums)
    for a, b in zip(steps, steps[1:]):
        data.append([max(0, int(round((y - x) * 10))) for x, y in zip(sums[a], sums[b])])
        times.append((run_time + dt.timedelta(hours=a)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    payload = {
        "source": "DWD ICON-EU",
        "run": run_time.strftime("%Y-%m-%dT%H:%MZ"),
        "stepHours": STEP_HOURS,
        "lat0": round(lat_of(rows[0]), 6), "dlat": round(abs(lat_of(rows[1]) - lat_of(rows[0])), 6), "nlat": len(rows),
        "lon0": round(lon0 + cols[0] * dlon, 6), "dlon": round(dlon * STEP_GRID, 6), "nlon": len(cols),
        "times": times,
        "rain": data,
    }
    with open(out_path, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    print(f"{out_path}: ICON-EU {payload['run']}, {len(times)} Zeitpunkte, {len(rows)}×{len(cols)} Punkte")


if __name__ == "__main__":
    # #714: optional eigenes Gebiet „S,N,W,E“, z. B. Mittelmeer: python fetch_rain.py out/rain_med.json 41.25,44.5,3.0,12.0
    if len(sys.argv) > 2:
        LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = map(float, sys.argv[2].split(","))
    main(sys.argv[1] if len(sys.argv) > 1 else "rain.json")
