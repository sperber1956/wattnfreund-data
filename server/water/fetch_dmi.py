"""
Wasserstände des DMI für alle Messpunkte der App vorab laden (#861).

Quelle: DMI (Danmarks Meteorologiske Institut), Sturmflutmodell DKSS, CC BY 4.0. Nicht über den Abfragedienst (EDR), der bei Andrang
        mit 429 abweist, sondern aus den fertigen Modelldateien: je Modell und Stunde eine GRIB1-Datei auf dem S3-Speicher des DMI.
        Der Wasserstand (Tabelle 128, Parameter 82, m über Mittelwasser) ist darin die erste Nachricht, ein Teilabruf genügt.
        Läufe 00/06/12/18 UTC, abrufbar gut dreieinhalb Stunden später, stündlich bis +120 h; drei Tage lang gespeichert.

Punkte, Modellwahl, Ausweichzellen und die 5-sm-Regel kommen über tools/wasser/leere_punkte.py aus dem Quelltext der App. Punkte von
Kartverket fehlen hier: Die fragt die App dort ab. Ein Punkt ohne Werte fehlt in der Datei, er wird nie gefüllt.

Ausgabe: {"source", "license", "created", "points": {id: {"model", "run", "at", "lat", "lon", "cm": [...]}}}
         at = wann die Werte vom DMI kamen (UTC), lat/lon = Zelle des Modells, cm = je Stunde ab run, auf ganze cm abgerundet.
         Gegenstück in der App: DmiFile.kt

Aufruf:  python fetch_dmi.py out/water_dmi.json [vorige Datei]
         Lässt sich ein Modell nicht laden, bleiben seine Punkte aus der vorigen Datei mit ihrem wahren Alter stehen. Ende mit 1, wenn gar
         nichts Neues kam.
"""
import datetime as dt
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/wasser"))
import leere_punkte as app  # noqa: E402

S3 = "https://dmi-opendata.s3.eu-north-1.amazonaws.com/forecastdata/{0}_SF/{0}_SF_{1}_{2}.grib"
HOURS = 120
RUN_EVERY_H = 6
RUNS_BACK = 5
PARALLEL = 8
# so groß ist die erste Nachricht höchstens (dkss_idw: 146 kB); danach wird genau ihre Länge geholt
FIRST_RANGE = 200_000
ISO = "%Y-%m-%dT%H:%M:%SZ"


def _u(b): return int.from_bytes(b, "big")
def _s(b): v = _u(b); return -(v & (1 << 8 * len(b) - 1) - 1) if v >> 8 * len(b) - 1 else v


class Field:
    """Erste Nachricht einer DKSS-Datei. GRIB1, regelmäßiges Gitter, einfach gepackt; alles andere ist ein Fehler, kein Wert"""

    def __init__(self, d):
        if d[:4] != b"GRIB" or d[7] != 1: raise ValueError("kein GRIB1")
        self.length = _u(d[4:7])
        if len(d) < self.length: raise ValueError("Nachricht unvollständig")
        d = d[:self.length]
        if d[-4:] != b"7777": raise ValueError("Nachricht ohne Ende")
        p = d[8:]; g = p[_u(p[:3]):]; b = g[_u(g[:3]):]; v = b[_u(b[:3]):]
        if (p[3], p[8], p[7], p[17], p[20]) != (128, 82, 192, 1, 10): raise ValueError("nicht der Wasserstand je Stunde")
        self.run = dt.datetime(2000 + p[12], p[13], p[14], p[15], p[16], tzinfo=dt.timezone.utc)
        self.step = _u(p[18:20])
        if g[5] != 0 or g[27] != 64 or b[4:6] != b"\0\0" or v[3] & 0xF0: raise ValueError("Gitter oder Packung unbekannt")
        self.ni, self.nj = _u(g[6:8]), _u(g[8:10])
        self.lat0, self.lon0, lat1, lon1 = (_s(g[i:i + 3]) / 1000 for i in (10, 13, 17, 20))
        self.dlat, self.dlon = (lat1 - self.lat0) / (self.nj - 1), (lon1 - self.lon0) / (self.ni - 1)
        self.bitmap, self.values, self.bits = b[6:], v[11:], v[10]
        a = _u(v[6:10])
        self.ref = (-1 if a >> 31 else 1) * (a & 0xFFFFFF) * 2.0 ** -24 * 16.0 ** ((a >> 24 & 0x7F) - 64)
        self.scale, self.dec = 2.0 ** _s(v[4:6]), 10.0 ** -_s(p[26:28])

    def index(self, lat, lon):
        """Nächste Zelle; None außerhalb des Modells. Genau zwischen zwei Zellen die südliche bzw. westliche wie der Abfragedienst des DMI
        (am 01.01.2027 für Arendal, Kristiansand und Luleå verglichen; die andere Zelle ist dort Land)"""
        i, j = (math.ceil(x - 0.5 - 1e-3) for x in ((lon - self.lon0) / self.dlon, (lat - self.lat0) / self.dlat))
        return j * self.ni + i if 0 <= i < self.ni and 0 <= j < self.nj else None

    def place(self, k): return self.lat0 + k // self.ni * self.dlat, self.lon0 + k % self.ni * self.dlon

    def value(self, k):
        """m über Mittelwasser; None = Land"""
        byte, bit = divmod(k, 8)
        if not self.bitmap[byte] >> 7 - bit & 1: return None
        n = int.from_bytes(self.bitmap[:byte], "big").bit_count() + (self.bitmap[byte] >> 8 - bit).bit_count()
        first = n * self.bits; end = first + self.bits
        raw = _u(self.values[first // 8:(end + 7) // 8]) >> -end % 8 & (1 << self.bits) - 1
        v = (self.ref + raw * self.scale) * self.dec
        if not -10 < v < 10: raise ValueError(f"Wasserstand {v} m")
        return v


def get(url, length):
    """Die ersten [length] Bytes. 403/404 = Datei gibt es (noch) nicht, sonst drei Versuche"""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes=0-{length - 1}", "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r: return r.read(length)
        except urllib.error.HTTPError as e:
            if e.code in (403, 404): raise FileNotFoundError(url) from e
            error = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            error = e
        time.sleep(2 * (attempt + 1))
    raise error


def url_of(model, run, hour):
    return S3.format(model.upper(), *((run + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H%M%SZ") for h in (0, hour)))


def load_model(model, now, get=get):
    """Alle Stunden des jüngsten vollständigen Laufs; None, wenn es keinen gibt"""
    newest = now.replace(hour=now.hour // RUN_EVERY_H * RUN_EVERY_H, minute=0, second=0, microsecond=0)
    for back in range(RUNS_BACK):
        run = newest - dt.timedelta(hours=back * RUN_EVERY_H)
        try:
            # die letzte Stunde zuerst: Ein Lauf, der noch hochgeladen wird, fällt damit gleich heraus
            length = Field(get(url_of(model, run, HOURS), FIRST_RANGE)).length

            def one(hour):
                url = url_of(model, run, hour)
                d = get(url, length)
                if len(d) >= 7 and _u(d[4:7]) > len(d): d = get(url, _u(d[4:7]))
                f = Field(d)
                if f.run != run or f.step != hour: raise ValueError(f"{url}: falscher Lauf oder falsche Stunde")
                return f
            with ThreadPoolExecutor(PARALLEL) as pool: return list(pool.map(one, range(HOURS + 1)))
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"::warning::DMI {model}, Lauf {run.strftime(ISO)}: {e}")
    return None


def series(fields, k):
    """cm je Stunde, abgerundet: Auf dem Weg in die Datei wird nie Wasser dazugerechnet. None, wenn eine Stunde fehlt"""
    v = [f.value(k) for f in fields]
    return None if any(x is None for x in v) else [math.floor(x * 100 + 1e-6) for x in v]


def build(models, points, asks, at):
    """{id: Eintrag} für alle Punkte, an denen die Modelle Werte haben. models: {name: [Field je Stunde]}, nur die geladenen"""
    def cell(m, place):
        if m not in models: raise LookupError(m)
        f = models[m][0]; k = f.index(*place)
        return None if k is None else (*f.place(k), series(models[m], k))

    out = {}
    for name, p in points.items():
        try: choice = app.waehle(cell, p, asks.get(name, p))
        # ein feineres Modell fehlt: kein gröberes nehmen, die App täte es auch nicht
        except LookupError: continue
        if choice:
            m, (lat, lon, cm) = choice
            out[name] = {"model": m, "run": models[m][0].run.strftime(ISO), "at": at.strftime(ISO), "lat": round(lat, 4), "lon": round(lon, 4), "cm": cm}
    return out


def end_of(e):
    """Letzter Zeitpunkt eines Eintrags; Fehler, wenn die App ihn nicht lesen könnte"""
    if not isinstance(e, dict): raise ValueError("kein Eintrag")
    cm = e["cm"]; dt.datetime.strptime(e["at"], ISO)
    if not isinstance(cm, list) or len(cm) < 2 or any(type(x) is not int or abs(x) >= 1000 for x in cm): raise ValueError("cm unbrauchbar")
    if any(type(e[k]) not in (int, float) or not math.isfinite(e[k]) for k in ("lat", "lon")): raise ValueError("Ort unbrauchbar")
    return dt.datetime.strptime(e["run"], ISO).replace(tzinfo=dt.timezone.utc) + dt.timedelta(hours=len(cm) - 1)


def merge(old, new, points, now):
    """Neues vor Altem, je Punkt. Altes bleibt, solange es lesbar ist, noch in die Zukunft reicht und der Punkt zur App gehört"""
    kept = {}
    for k, e in old.items():
        if k not in points: continue
        try:
            if end_of(e) > now: kept[k] = e
        except (ValueError, KeyError, TypeError) as x: print(f"::warning::voriger Eintrag {k} verworfen: {x!r}")
    return {**kept, **{k: e for k, e in new.items() if k not in kept or e["run"] >= kept[k]["run"]}}


def old_points(path):
    if not path or not os.path.exists(path): return {}
    try:
        with open(path) as f: points = json.load(f)["points"]
        if not isinstance(points, dict): raise ValueError("points hat den falschen Aufbau")
        return points
    except (ValueError, KeyError, TypeError) as e:
        print(f"::warning::vorige Datei nicht lesbar: {e}"); return {}


def main(out_path, old_path=None):
    start = time.time(); now = dt.datetime.now(dt.timezone.utc)
    points, asks, _, kartverket = app.quelltext()
    points = {k: p for k, p in points.items() if k not in kartverket}
    models = {}
    for m in sorted({m for k, p in points.items() for m in app.modelle(*asks.get(k, p))}):
        fields = load_model(m, now)
        if fields: models[m] = fields
        else: print(f"::warning::DMI {m} nicht verfügbar, ältere Werte bleiben")
    new = build(models, points, asks, now)
    if not new: sys.exit("DMI: keine neuen Wasserstände")
    merged = merge(old_points(old_path), new, points, now)
    with open(out_path, "w") as f:
        json.dump({"source": "DMI, DKSS", "license": "CC BY 4.0", "created": now.strftime(ISO), "points": merged}, f, separators=(",", ":"))
    runs = ", ".join(f"{m} {f[0].run:%d.%m. %H} UTC" for m, f in models.items())
    print(f"{out_path}: {len(merged)} von {len(points)} Punkten, davon {len(new)} neu; {runs}; {time.time() - start:.0f} s")


if __name__ == "__main__":
    main(*(sys.argv[1:] or ["water_dmi.json"]))
