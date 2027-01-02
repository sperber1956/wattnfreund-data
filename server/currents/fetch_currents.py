"""
Erzeugt die Strömungsdatei für die App (data/remote/current/CurrentRepository.kt).

Quelle 1: BSH-Strömungsvorhersage für Segler, Gebiet Deutsche Bucht (db),
          GRIB2, ≈ 0,9 km Raster, 15-min-Schritte, 3 Tage, frei ohne Konto.
          ftp://ftp.bsh.de/Stroemungsvorhersagen/grib2/Nordsee/Current_db_YYYYMMDDHH_0N.grb2
          Werte = mittlere Strömung der oberen 5 m.
Quelle 2: Copernicus Marine NWSHELF (cmems_mod_nws_phy-cur_anfc_1.5km-2D_PT1H-i),
          nur wenn die BSH-Daten nicht abrufbar sind.
          Zugangsdaten über COPERNICUSMARINE_SERVICE_USERNAME / _PASSWORD.

Ausgabe: stündliche Gitter für Ostfriesland (currents.json) und Jade bis Sylt (currents_nord.json), u/v in cm/s (Ganzzahl), null = Land/trocken,
         Reihenfolge [Zeit][Breite][Länge].

Aufruf:  python fetch_currents.py out/currents.json
"""
import datetime as dt
import json
import math
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common"))
from copernicus import published  # noqa: E402

# Ausschnitte: (Datei, Süd, Nord, West, Ost, jeder n-te Gitterpunkt)
#   currents.json       Ems bis Jade, Festland bis nördlich der Inseln, bis Helgoland (volle Auflösung ≈ 0,9 km)
#   currents_nord.json  Jade, Weser, Elbe bis Stade, Dithmarschen, Nordfriesland bis Sylt (≈ 1,8 km);
#                       das BSH-Gitter endet bei 53,23° N und 9,49° O (Weser oberhalb Brake, Elbe oberhalb Stade fehlen)
BOXES = [
    ("currents.json", 53.30, 54.25, 6.40, 8.20, 1),
    ("currents_nord.json", 53.23, 55.15, 8.10, 9.50, 2),
]
LAT_MIN, LAT_MAX = 53.30, 54.25   # Ausschnitt der ersten Datei (Copernicus-Reserve)
LON_MIN, LON_MAX = 6.40, 8.20
HOURS_BACK, HOURS_AHEAD = 3, 72

BSH_DIR = "ftp://ftp.bsh.de/Stroemungsvorhersagen/grib2/Nordsee/"
COPERNICUS_PRODUCT = "NWSHELF_ANALYSISFORECAST_PHY_004_013"
COPERNICUS_DATASET = "cmems_mod_nws_phy-cur_anfc_1.5km-2D_PT1H-i"


def window():
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    return now, now - dt.timedelta(hours=HOURS_BACK), now + dt.timedelta(hours=HOURS_AHEAD)


def cm(x):
    return None if x is None or math.isnan(x) else int(round(x * 100))


# ── BSH ──────────────────────────────────────────────────────────────────────

def from_bsh(boxes):
    import eccodes

    listing = urllib.request.urlopen(BSH_DIR, timeout=60).read().decode()
    runs = sorted(set(re.findall(r"Current_db_(\d{10})_0\d\.grb2(?!\.)", listing)))
    if not runs:
        raise RuntimeError("keine BSH-Datei für die Deutsche Bucht gefunden")
    run = runs[-1]

    now, t_from, t_to = window()
    fields = {}          # Zeit → {"u": werte, "v": werte}
    grid = None
    for day in range(3):
        name = f"Current_db_{run}_0{day}.grb2"
        if name not in listing:
            continue
        with tempfile.NamedTemporaryFile(suffix=".grb2") as tmp:
            tmp.write(urllib.request.urlopen(BSH_DIR + name, timeout=300).read())
            tmp.flush()
            with open(tmp.name, "rb") as f:
                while (h := eccodes.codes_grib_new_from_file(f)) is not None:
                    try:
                        date, time = eccodes.codes_get(h, "dataDate"), eccodes.codes_get(h, "dataTime")
                        if time % 100:            # nur volle Stunden
                            continue
                        t = dt.datetime.strptime(f"{date}{time:04d}", "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
                        if not t_from <= t <= t_to:
                            continue
                        param = eccodes.codes_get(h, "parameterNumber")   # 2 = u, 3 = v
                        if param not in (2, 3):
                            continue
                        if grid is None:
                            grid = {k: eccodes.codes_get(h, k) for k in (
                                "Ni", "Nj", "latitudeOfFirstGridPointInDegrees",
                                "longitudeOfFirstGridPointInDegrees",
                                "iDirectionIncrementInDegrees", "jDirectionIncrementInDegrees",
                                "jScansPositively", "missingValue")}
                        fields.setdefault(t, {})["u" if param == 2 else "v"] = eccodes.codes_get_values(h)
                    finally:
                        eccodes.codes_release(h)

    times = sorted(t for t, f in fields.items() if "u" in f and "v" in f)
    if len(times) < 2 or grid is None:
        raise RuntimeError(f"BSH-Lauf {run}: zu wenige Zeitschritte")
    if not grid["jScansPositively"]:
        raise RuntimeError("unerwartete Gitterorientierung (jScansPositively=0)")

    ni, nj = grid["Ni"], grid["Nj"]
    lat0, lon0 = grid["latitudeOfFirstGridPointInDegrees"], grid["longitudeOfFirstGridPointInDegrees"]
    dlat, dlon = grid["jDirectionIncrementInDegrees"], grid["iDirectionIncrementInDegrees"]
    missing = grid["missingValue"]

    out = {}
    for name, la_min, la_max, lo_min, lo_max, step in boxes:
        rows = [j for j in range(nj) if la_min <= lat0 + j * dlat <= la_max][::step]
        cols = [i for i in range(ni) if lo_min <= lon0 + i * dlon <= lo_max][::step]

        def pack(var):
            res = []
            for t in times:
                values = fields[t][var]
                for j in rows:
                    for i in cols:
                        x = values[j * ni + i]
                        res.append(None if x == missing else cm(float(x)))
            return res

        out[name] = {
            "source": f"BSH Strömungsvorhersage Deutsche Bucht, Lauf {run}",
            "provider": "BSH",
            # Alter der Vorhersage (#913); "generated" ist nur die Zeit des Ladelaufs
            "run": dt.datetime.strptime(run, "%Y%m%d%H").strftime("%Y-%m-%dT%H:%MZ"),
            "generated": now.isoformat(),
            "lat0": lat0 + rows[0] * dlat, "dlat": dlat * step, "nlat": len(rows),
            "lon0": lon0 + cols[0] * dlon, "dlon": dlon * step, "nlon": len(cols),
            "t0": int(times[0].timestamp()), "dt": int((times[1] - times[0]).total_seconds()), "nt": len(times),
            "u": pack("u"), "v": pack("v"),
        }
    return out


# ── Copernicus (Reserve) ─────────────────────────────────────────────────────

def from_copernicus(la_min=LAT_MIN, la_max=LAT_MAX, lo_min=LON_MIN, lo_max=LON_MAX, step=1):
    import copernicusmarine

    now, t_from, t_to = window()
    ds = copernicusmarine.open_dataset(
        dataset_id=COPERNICUS_DATASET,
        variables=["uo", "vo"],
        minimum_latitude=la_min, maximum_latitude=la_max,
        minimum_longitude=lo_min, maximum_longitude=lo_max,
        start_datetime=t_from.isoformat(), end_datetime=t_to.isoformat(),
    )
    if "depth" in ds.dims:
        ds = ds.isel(depth=0)
    ds = ds.sortby("latitude").sortby("longitude").sortby("time")
    ds = ds.isel(latitude=slice(None, None, step), longitude=slice(None, None, step))
    lats, lons = ds["latitude"].values, ds["longitude"].values
    times = ds["time"].values.astype("datetime64[s]").astype("int64")

    def pack(var):
        return [cm(float(x)) for x in ds[var].values.astype("float64").ravel()]

    return {
        "source": "Copernicus Marine Service, " + COPERNICUS_DATASET,
        "provider": "COPERNICUS",
        "published": published(COPERNICUS_PRODUCT, COPERNICUS_DATASET),   # den Modelllauf nennt Copernicus nicht (#913)
        "generated": now.isoformat(),
        "lat0": float(lats[0]), "dlat": float(lats[1] - lats[0]), "nlat": int(len(lats)),
        "lon0": float(lons[0]), "dlon": float(lons[1] - lons[0]), "nlon": int(len(lons)),
        "t0": int(times[0]), "dt": int(times[1] - times[0]), "nt": int(len(times)),
        "u": pack("uo"), "v": pack("vo"),
    }


def main(out_path):
    """out_path: Pfad der ersten Datei; die weiteren landen im selben Ordner"""
    import os
    folder = os.path.dirname(out_path) or "."
    names = {b[0]: (os.path.join(folder, b[0]) if i else out_path) for i, b in enumerate(BOXES)}
    try:
        payloads = from_bsh(BOXES)
    except Exception as e:
        print(f"BSH nicht verfügbar ({e}) – nehme Copernicus", file=sys.stderr)
        payloads = {b[0]: from_copernicus(*b[1:]) for b in BOXES}
    for name, payload in payloads.items():
        with open(names[name], "w") as f:
            json.dump(payload, f, separators=(",", ":"))
        print(f"{names[name]}: {payload['source']}, {payload['nlat']}×{payload['nlon']} Punkte, "
              f"{payload['nt']} Stunden")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "currents.json")
