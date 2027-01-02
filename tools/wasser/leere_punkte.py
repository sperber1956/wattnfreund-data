#!/usr/bin/env python3
"""Prüft am Dienst, ob jeder DMI- und Kartverket-Punkt der App Wasserstände bekommt (#810).

    python3 tools/wasser/leere_punkte.py            # vor jeder Veröffentlichung und für neue Punkte
    python3 tools/wasser/leere_punkte.py --selbsttest   # ohne Netz

Liest Punkte, Orte der Abfrage und bekannte Lücken aus dem Quelltext. DMI: das Raster aller Modelle zu einem Zeitpunkt (sechs
Abfragen statt Hunderter, der Dienst weist sonst mit 429 ab), dann die Regel der App: Modelle der Reihe nach, nächste Zelle,
höchstens 5 sm vom Hafenpunkt. Kartverket: jeder Punkt einzeln.

Ende mit 1, wenn ein Punkt ohne Werte ist, der nicht in DmiCells.WITHOUT_VALUES steht, und mit 2, wenn sich etwas nicht prüfen ließ.
"""
import json, math, re, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ORDNER = Path(__file__).resolve().parents[2] / "shared/src/commonMain/kotlin/de/wattnfreund/data/repository"
DMI = "https://opendataapi.dmi.dk/v1/forecastedr/collections"
# Ausschnitte je Modell (West, Süd, Ost, Nord), zusammen das Gebiet aller Punkte
RASTER = {"dkss_nsbs": [(4, 48.5, 13, 62), (13, 53, 31, 66)], "dkss_ws": [(6.1, 53.2, 9.1, 55.75)], "dkss_idw": [(9.3, 53.5, 14.9, 57.65)],
          "dkss_lf": [(8.1, 56.4, 10.4, 57.15)], "dkss_lb": [(9.45, 55.2, 10.05, 55.75)]}
MAX_SM = 5.0
ZAHL = r"(-?[\d.]+)"


def quelltext():
    """Punkte {id: (lat, lon)}, Orte der Abfrage, bekannte Lücken, Kartverket-Punkte. Im öffentlichen Daten-Repo liegt der Quelltext der App
    nicht, dort steht dasselbe in punkte.json (server/oeffentlich/bauen.py, #912)"""
    if not ORDNER.exists():
        d = json.loads(Path(__file__).with_name("punkte.json").read_text())
        return {k: tuple(v) for k, v in d["punkte"].items()}, {k: tuple(v) for k, v in d["fragen"].items()}, set(d["luecken"]), set(d["kartverket"])
    tide, cells, kv = ((ORDNER / f).read_text() for f in ("TideRepository.kt", "DmiCells.kt", "Kartverket.kt"))
    punkte = {k: (float(a), float(b)) for k, a, b in re.findall(rf'"(dmi_\w+)"\s*to Triple\({ZAHL}, {ZAHL},', tide)}
    fragen = {k: (float(a), float(b)) for k, a, b in re.findall(rf'"(dmi_\w+)" to \({ZAHL} to {ZAHL}\)', cells)}
    luecken = set(re.findall(r'"(dmi_\w+)"', cells[cells.index("val WITHOUT_VALUES"):]))
    kartverket = set(re.findall(r'"(dmi_\w+)"', kv[kv.index("val STATIONS"):kv.index("const val STORED_DAYS")]))
    if len(punkte) < 250 or not fragen or not luecken or not kartverket or not (set(fragen) | luecken | kartverket) <= set(punkte):
        sys.exit("Quelltext nicht verstanden: Aufbau von TideRepository.kt, DmiCells.kt oder Kartverket.kt geändert")
    return punkte, fragen, luecken, kartverket


def modelle(lat, lon):
    """wie DmiPoints.modelsFor"""
    m = []
    if 56.461 <= lat <= 57.109 and 8.138 <= lon <= 10.385 and not (lat < 56.8 and lon > 9.5): m.append("dkss_lf")
    if lon < 9.0:
        if 53.225 <= lat <= 55.692 and lon >= 6.181: m.append("dkss_ws")
    else:
        if 53.587 <= lat <= 57.596 and 9.34 <= lon <= 14.826: m.append("dkss_idw")
        if 55.246 <= lat <= 55.71 and 9.493 <= lon <= 10.018: m.append("dkss_lb")
    return m + ["dkss_nsbs"]


def sm(a, b):
    return 60 * math.hypot(b[0] - a[0], (b[1] - a[1]) * math.cos(math.radians(a[0])))


def waehle(zelle, punkt, frage):
    """Regel der App: Modelle der Reihe nach, nächste Zelle [zelle](modell, ort) → (lat, lon, wert oder None), höchstens MAX_SM vom Punkt.
    (modell, zelle) oder None. Auch für server/water/fetch_dmi.py"""
    for m in modelle(*frage):
        z = zelle(m, frage)
        if z and z[2] is not None and sm(punkt, z) <= MAX_SM: return m, z
    return None


def modell_mit_werten(raster, punkt, frage):
    """Modell, das die App nimmt, oder None. raster: {modell: [(lat, lon, wert oder None)]}"""
    wahl = waehle(lambda m, ort: min(raster[m], key=lambda z: sm(ort, z)), punkt, frage)
    return wahl and wahl[0]


def lade(url):
    for versuch in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r: return r.read().decode()
        except (urllib.error.URLError, TimeoutError) as e:
            fehler = e; time.sleep(5 * (versuch + 1))
    print(f"Nicht prüfbar: {url.split('?')[0]}: {fehler}"); sys.exit(2)


def dmi_raster():
    zeit = time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(time.time() + 6 * 3600)); raster = {}
    for m, ausschnitte in RASTER.items():
        for box in ausschnitte:
            q = urllib.parse.urlencode({"bbox": ",".join(map(str, box)), "crs": "crs84", "f": "GeoJSON", "parameter-name": "sea-mean-deviation", "datetime": zeit})
            f = json.loads(lade(f"{DMI}/{m}/cube?{q}"))["features"]
            raster.setdefault(m, []).extend((x["geometry"]["coordinates"][1], x["geometry"]["coordinates"][0], x["properties"].get("sea-mean-deviation")) for x in f)
            time.sleep(3)
        if not any(z[2] is not None for z in raster[m]): print(f"Nicht prüfbar: {m} ohne einen einzigen Wert"); sys.exit(2)
    return raster


def kartverket_hat_werte(lat, lon):
    tag = lambda d: time.strftime("%Y-%m-%dT00:00", time.gmtime(time.time() + d * 86400))
    q = urllib.parse.urlencode({"tide_request": "locationdata", "lat": lat, "lon": lon, "fromtime": tag(-1), "totime": tag(7), "datatype": "all",
                                "refcode": "msl", "interval": 60, "tzone": 0, "dst": 0, "lang": "en"})
    m = re.search(r'<data type="forecast"[^>]*>(.*?)</data>', lade(f"https://vannstand.kartverket.no/tideapi.php?{q}"), re.S)
    return bool(m) and m[1].count("<waterlevel") >= 24


def selbsttest():
    punkte, fragen, luecken, kartverket = quelltext()
    assert modelle(55.0, 8.5) == ["dkss_ws", "dkss_nsbs"] and modelle(57.05, 9.93) == ["dkss_lf", "dkss_idw", "dkss_nsbs"]
    assert not luecken & set(fragen) and not luecken & kartverket and all(sm(punkte[k], f) <= MAX_SM for k, f in fragen.items())
    p = punkte["dmi_hanstholm"]; nah, leer = (57.125, 8.542, 0.2), (p[0], p[1], None)
    assert modell_mit_werten({"dkss_nsbs": [leer, nah]}, p, p) is None                      # die nächste Zelle ist leer
    assert modell_mit_werten({"dkss_nsbs": [leer, nah]}, p, fragen["dmi_hanstholm"]) == "dkss_nsbs"
    assert modell_mit_werten({"dkss_nsbs": [(55.7, 6.2, 0.8)]}, p, fragen["dmi_hanstholm"]) is None   # Wert vom Modellrand
    print("Selbsttest in Ordnung")


def main():
    if "--selbsttest" in sys.argv: return selbsttest()
    punkte, fragen, luecken, kartverket = quelltext()
    raster = dmi_raster()
    leer = {k for k, p in punkte.items() if k not in kartverket and not modell_mit_werten(raster, p, fragen.get(k, p))}
    for k in sorted(kartverket):
        if not kartverket_hat_werte(*punkte[k]): leer.add(k)
        time.sleep(1)
    print(f"{len(punkte)} Punkte ({len(kartverket)} bei Kartverket), {len(fragen)} an der Nachbarzelle abgefragt, {len(leer)} ohne Werte")
    for k in sorted(luecken - leer): print(f"  {k}: hat jetzt Werte. Am Pegel messen, dann aus DmiCells.WITHOUT_VALUES streichen")
    neu = sorted(leer - luecken)
    for k in neu: print(f"  FEHLT {k} {fragen.get(k, punkte[k])}: keine Werte")
    if neu: sys.exit(1)
    print("Keine neuen Lücken")


if __name__ == "__main__": main()
