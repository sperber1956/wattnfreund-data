"""
Seegangsdatei Mittelmeer für die App (#651), gleiches Format wie fetch_waves.py (waves.json).

Quelle: Copernicus Marine Service, Mediterranean Sea Waves Analysis and Forecast (MEDWAM),
        Datensatz cmems_mod_med_wav_anfc_4.2km_PT1H-i, ≈ 4,2 km Raster, stündlich.
        VHM0 – signifikante Wellenhöhe (Windsee + Dünung), m
        VHM0_SW1 – signifikante Höhe der primären Dünung, m
        VMDR_SW1 – mittlere Richtung der primären Dünung, Grad (woher sie kommt)
        Zugang: Konto bei https://data.marine.copernicus.eu (Umgebung COPERNICUSMARINE_SERVICE_USERNAME/_PASSWORD
        oder `copernicusmarine login`). Lizenz: Copernicus Marine Service, frei auch kommerziell, Quelle nennen.

Ausgabe: westliches Mittelmeer (Golfe du Lion bis Ligurien, Korsika), jeder 2. Gitterpunkt (≈ 8 km),
         3-h-Schritte bis +48 h. Höhen in dm, Richtung in Grad, null = Land. Reihenfolge [Zeit][Breite][Länge].

Aufruf:  python fetch_waves_med.py out/waves_med.json
"""
import datetime as dt
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common"))
from copernicus import published  # noqa: E402

LAT_MIN, LAT_MAX = 41.3, 44.5
LON_MIN, LON_MAX = 3.0, 12.0   # #651: bis Argentario und Giglio mit Reserve (vorher 10,0)
STEP_GRID = 2
STEP_HOURS = 3
HOURS_AHEAD = 48
PRODUCT = "MEDSEA_ANALYSISFORECAST_WAV_006_017"
DATASET = "cmems_mod_med_wav_anfc_4.2km_PT1H-i"
VARS = {"swh": "VHM0", "swell": "VHM0_SW1", "swellDir": "VMDR_SW1"}


def main(out_path):
    import copernicusmarine
    import xarray as xr
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - dt.timedelta(hours=now.hour % STEP_HOURS)
    end = start + dt.timedelta(hours=HOURS_AHEAD)
    with tempfile.TemporaryDirectory() as tmp:
        copernicusmarine.subset(
            dataset_id=DATASET, variables=list(VARS.values()),
            minimum_longitude=LON_MIN, maximum_longitude=LON_MAX,
            minimum_latitude=LAT_MIN, maximum_latitude=LAT_MAX,
            start_datetime=start.strftime("%Y-%m-%dT%H:%M:%S"), end_datetime=end.strftime("%Y-%m-%dT%H:%M:%S"),
            output_directory=tmp, output_filename="med.nc", disable_progress_bar=True)
        d = xr.open_dataset(f"{tmp}/med.nc").load()
    d = d.sel(time=d.time[::STEP_HOURS]).isel(latitude=slice(None, None, STEP_GRID), longitude=slice(None, None, STEP_GRID))
    lats, lons = d.latitude.values, d.longitude.values        # Süd → Nord, West → Ost

    def field(var, t, scale):
        a = d[VARS[var]].isel(time=t).values
        return [[None if (v != v) else (int(round(v)) % 360 if scale == 0 else int(round(v * scale))) for v in row] for row in a]

    times, data = [], {k: [] for k in VARS}
    for t in range(d.sizes["time"]):
        times.append(str(d.time.values[t])[:16] + ":00Z")
        data["swh"].append(field("swh", t, 10))
        data["swell"].append(field("swell", t, 10))
        data["swellDir"].append(field("swellDir", t, 0))
    payload = {
        "source": "Copernicus Marine MEDWAM",
        # Beginn des Ausschnitts, nicht der Modelllauf: Den nennt Copernicus nicht. Bleibt für ältere App-Versionen (#913)
        "run": start.strftime("%Y-%m-%dT%H:%MZ"),
        "published": published(PRODUCT, DATASET),
        "lat0": round(float(lats[0]), 6), "dlat": round(float(lats[1] - lats[0]), 6), "nlat": len(lats),
        "lon0": round(float(lons[0]), 6), "dlon": round(float(lons[1] - lons[0]), 6), "nlon": len(lons),
        "times": times, **data,
    }
    with open(out_path, "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    print(f"{out_path}: MEDWAM ab {payload['run']}, {len(times)} Zeitpunkte, {len(lats)}×{len(lons)} Punkte")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "waves_med.json")
