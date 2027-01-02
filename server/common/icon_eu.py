"""
ICON-EU aus der DWD-Open-Data-Ablage (seit 12/2026):
    https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/<VAR>/r/<JJJJ-MM-TTTHH:00>/s/PT<hhh>H00M.grib2
Die Felder liegen dort nur noch auf dem nativen Dreiecksgitter (gridType unstructured_grid). Die Lage jeder Zelle
steht in CLAT/CLON; hier wird auf ein reguläres 0,0625°-Gitter umgerechnet (nächste Zelle), damit fetch_wind.py
und fetch_rain.py weiterarbeiten wie mit dem früheren „regular-lat-lon“-Produkt.
"""
import bz2
import datetime as dt
import re
import tempfile
import urllib.request

import numpy as np

BASE = "https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/"
RES = 0.0625


def latest_run(now, var, hours_needed):
    """Jüngster Lauf, dessen Schritt jetzt + hours_needed schon hochgeladen ist → (Lauf-Kennung, Laufzeit UTC)"""
    listing = urllib.request.urlopen(f"{BASE}{var}/r/", timeout=60).read().decode()
    runs = sorted(set(re.findall(r'href="(\d{4}-\d\d-\d\dT\d\d)%3A00/"', listing)), reverse=True)
    for run in runs:
        run_time = dt.datetime.strptime(run, "%Y-%m-%dT%H").replace(tzinfo=dt.timezone.utc)
        need = int((now - run_time).total_seconds() // 3600) + hours_needed
        try:
            steps = urllib.request.urlopen(f"{BASE}{var}/r/{run}%3A00/s/", timeout=60).read().decode()
        except Exception:
            continue
        if f"PT{need:03d}H00M.grib2" in steps:
            return run, run_time
    raise RuntimeError("kein vollständiger ICON-EU-Lauf gefunden")


def field_url(var, run, step):
    return f"{BASE}{var}/r/{run}%3A00/s/PT{step:03d}H00M.grib2"


def _values(url):
    import eccodes
    raw = urllib.request.urlopen(url, timeout=180).read()
    if raw[:3] == b"BZh":
        raw = bz2.decompress(raw)
    with tempfile.NamedTemporaryFile(suffix=".grib2") as tmp:
        tmp.write(raw)
        tmp.flush()
        with open(tmp.name, "rb") as f:
            h = eccodes.codes_grib_new_from_file(f)
            values = eccodes.codes_get_values(h)
            eccodes.codes_release(h)
    return np.asarray(values)


class Regridder:
    """Nächste ICON-Zelle für jeden Punkt eines regulären Gitters im Ausschnitt"""

    def __init__(self, run, lat_min, lat_max, lon_min, lon_max):
        from scipy.spatial import cKDTree
        clat = _values(field_url("CLAT", run, 0))
        clon = _values(field_url("CLON", run, 0))
        self.nj = int(round((lat_max - lat_min) / RES)) + 1
        self.ni = int(round((lon_max - lon_min) / RES)) + 1
        self.lat_min, self.lon_min = lat_min, lon_min
        lats = lat_min + np.arange(self.nj) * RES
        lons = lon_min + np.arange(self.ni) * RES
        glon, glat = np.meshgrid(lons, lats)
        # Abstand in Grad mit Längen-Stauchung – reicht für „nächste Zelle“
        k = np.cos(np.radians((lat_min + lat_max) / 2))
        tree = cKDTree(np.column_stack([clat, clon * k]))
        _, self.idx = tree.query(np.column_stack([glat.ravel(), glon.ravel() * k]))

    def grid(self):
        """Gitterbeschreibung wie die früheren GRIB-Schlüssel (Süd → Nord, West → Ost)"""
        return {"Ni": self.ni, "Nj": self.nj,
                "latitudeOfFirstGridPointInDegrees": self.lat_min, "longitudeOfFirstGridPointInDegrees": self.lon_min,
                "iDirectionIncrementInDegrees": RES, "jDirectionIncrementInDegrees": RES, "jScansPositively": 1}

    def read(self, url):
        return self.grid(), _values(url)[self.idx]
