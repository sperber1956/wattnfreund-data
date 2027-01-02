"""
Erzeugt das Windfeld für die animierte Windkarte der App (ui/components/WindField.kt).

Quelle: DWD, Regionalmodell ICON-EU, Open Data, GRIB2, natives Gitter auf 0,0625° umgerechnet, stündlich bis +120 h,
        Läufe alle 3 h (00, 03, … 21 UTC; die langen um 00/06/12/18).
        https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/<VAR>/r/<Lauf>/s/ (natives Gitter, umgerechnet in ../common/icon_eu.py)
        u_10m, v_10m – Wind in 10 m Höhe nach Osten bzw. Norden, m/s

Ausgabe: ganze Nordsee (Ärmelkanal bis Ålesund, Schottland bis Kattegat), jeder 2. Gitterpunkt
         (0,125° ≈ 8–14 km), 3-h-Schritte bis +48 h ab jetzt.
         u und v in dm/s (Ganzzahl), je Zeitpunkt eine flache Liste [Breite Süd → Nord][Länge West → Ost].

Aufruf:  python fetch_wind.py out/wind.json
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
VARS = {"u_10m": "U_10M", "v_10m": "V_10M"}




def main(out_path):
    now = dt.datetime.now(dt.timezone.utc)
    run, run_time = latest_run(now, "V_10M", HOURS_AHEAD)
    rg = Regridder(run, LAT_MIN, LAT_MAX, LON_MIN, LON_MAX)
    # ab dem letzten 3-h-Schritt vor jetzt
    first = max(0, int((now - run_time).total_seconds() // 3600) // STEP_HOURS * STEP_HOURS)

    grid = rows = cols = None
    times, us, vs = [], [], []
    for step in range(first, first + HOURS_AHEAD + 1, STEP_HOURS):
        fields = {}
        for var, tag in VARS.items():
            g, values = rg.read(field_url(tag, run, step))
            if grid is None:
                grid = g
                lat0, lon0 = g["latitudeOfFirstGridPointInDegrees"], g["longitudeOfFirstGridPointInDegrees"]
                dlat = g["jDirectionIncrementInDegrees"] * (1 if g["jScansPositively"] else -1)
                dlon = g["iDirectionIncrementInDegrees"]
                lon0 = lon0 - 360 if lon0 > 180 else lon0
                lat_of = lambda j: lat0 + j * dlat
                rows = sorted((j for j in range(g["Nj"]) if LAT_MIN - 1e-6 <= lat_of(j) <= LAT_MAX + 1e-6), key=lat_of)
                rows = rows[::STEP_GRID]                               # Süd → Nord
                cols = [i for i in range(g["Ni"]) if LON_MIN - 1e-6 <= lon0 + i * dlon <= LON_MAX + 1e-6][::STEP_GRID]
            ni = grid["Ni"]
            fields[var] = [int(round(values[j * ni + i] * 10)) for j in rows for i in cols]
        us.append(fields["u_10m"])
        vs.append(fields["v_10m"])
        times.append((run_time + dt.timedelta(hours=step)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    payload = {
        "source": "DWD ICON-EU",
        "run": run_time.strftime("%Y-%m-%dT%H:%MZ"),
        "lat0": round(lat_of(rows[0]), 6), "dlat": round(abs(lat_of(rows[1]) - lat_of(rows[0])), 6), "nlat": len(rows),
        "lon0": round(lon0 + cols[0] * dlon, 6), "dlon": round(dlon * STEP_GRID, 6), "nlon": len(cols),
        "times": times,
        "u": us, "v": vs,
    }
    with open(out_path, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    print(f"{out_path}: ICON-EU {payload['run']}, {len(times)} Zeitpunkte, {len(rows)}×{len(cols)} Punkte")


if __name__ == "__main__":
    # #714: optional eigenes Gebiet „S,N,W,E“, z. B. Mittelmeer: python fetch_wind.py out/wind_med.json 41.25,44.5,3.0,12.0
    if len(sys.argv) > 2:
        LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = map(float, sys.argv[2].split(","))
    main(sys.argv[1] if len(sys.argv) > 1 else "wind.json")
