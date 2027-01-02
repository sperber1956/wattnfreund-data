"""
Seegangsdatei für alle Reviere außerhalb von waves.json und waves_med.json (#807).

Quelle: DWD, Europa-Wellenmodell EWAM, Open Data, GRIB2, Raster 0,05° x 0,1° (≈ 5,5 km), stündlich bis +78 h,
        Läufe 00 und 12 UTC. https://opendata.dwd.de/weather/maritime/wave_models/ewam/grib/HH/swh/
        swh – signifikante Wellenhöhe (Windsee + Dünung), m. Die Dünung bleibt weg: Das hält die Datei klein, und die
        Regel „Dünung auf die Küste zu“ (WaveState) gilt ohnehin nur für die deutsche Küste.

Ausgabe: mehrere Gebiete (AREAS), 3-h-Schritte. Je Zeitpunkt eine Zeichenkette statt verschachtelter Listen – klein und auf
         dem Handy schnell gelesen: ein Zeichen je Punkt, Süd → Nord, darin West → Ost. Leerzeichen = Land oder Eis,
         sonst Höhe in dm: ALPHABET[dm], ab 8,9 m das letzte Zeichen. Gegenstück: WaveRepository.kt (EuGrid).

Aufruf:  python fetch_waves_eu.py out/waves_eu.json
"""
import datetime as dt
import json
import sys

from fetch_waves import HOURS_AHEAD, STEP_HOURS, latest_run, read_field

BASE = "https://opendata.dwd.de/weather/maritime/wave_models/ewam/grib/"
# Süd, Nord, West, Ost – alle Reviere des Netzes mit Rand; bei neuen Ländern erweitern
AREAS = [(51.0, 66.0, 2.0, 31.0), (36.0, 45.0, -6.0, 10.5)]
# druckbare Zeichen ohne " und \, damit JSON nichts maskieren muss
ALPHABET = "".join(chr(c) for c in range(35, 127) if chr(c) != "\\")[:90]


def main(out_path):
    run, hh = latest_run(BASE, "EWAM", {"swh": "SWH"})
    run_time = dt.datetime.strptime(run, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    now = dt.datetime.now(dt.timezone.utc)
    first = max(0, int((now - run_time).total_seconds() // 3600) // STEP_HOURS * STEP_HOURS - STEP_HOURS)

    times, areas = [], None
    for step in range(first, HOURS_AHEAD + 1, STEP_HOURS):
        g, values = read_field(f"{BASE}{hh}/swh/EWAM_SWH_{run}_{step:03d}.grib2.bz2")
        ni, nj, miss = g["Ni"], g["Nj"], g["missingValue"]
        lat0, dlat = g["latitudeOfFirstGridPointInDegrees"], g["jDirectionIncrementInDegrees"]    # Nord → Süd
        lon0, dlon = g["longitudeOfFirstGridPointInDegrees"], g["iDirectionIncrementInDegrees"]
        lon0 = (lon0 + 180) % 360 - 180
        if areas is None:
            areas = []
            for south, north, west, east in AREAS:
                rows = [j for j in range(nj) if south - 1e-6 <= lat0 - j * dlat <= north + 1e-6][::-1]
                cols = [i for i in range(ni) if west - 1e-6 <= lon0 + i * dlon <= east + 1e-6]
                areas.append((rows, cols, {
                    "lat0": round(lat0 - rows[0] * dlat, 6), "dlat": round(dlat, 6), "nlat": len(rows),
                    "lon0": round(lon0 + cols[0] * dlon, 6), "dlon": round(dlon, 6), "nlon": len(cols), "swh": []}))
        for rows, cols, out in areas:
            out["swh"].append("".join(
                " " if (v := values[j * ni + i]) >= miss or v != v else ALPHABET[min(len(ALPHABET) - 1, max(0, int(round(v * 10))))]
                for j in rows for i in cols))
        times.append((run_time + dt.timedelta(hours=step)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if not any(c != " " for _, _, out in areas for c in out["swh"][0]):
        raise RuntimeError("EWAM ohne Werte")
    with open(out_path, "w") as f:
        json.dump({"source": "DWD EWAM", "run": run_time.strftime("%Y-%m-%dT%H:%MZ"), "times": times,
                   "areas": [out for _, _, out in areas]}, f, separators=(",", ":"))
    print(f"{out_path}: EWAM {run}, {len(times)} Zeitpunkte, " + ", ".join(f"{len(r)}×{len(c)}" for r, c, _ in areas) + " Punkte")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "waves_eu.json")
