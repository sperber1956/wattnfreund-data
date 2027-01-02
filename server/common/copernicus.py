"""
Wann Copernicus Marine einen Datensatz zuletzt erneuert hat (#913). Den Modelllauf nennt der Dienst nicht, diese Zeit steht im öffentlichen
Verzeichnis, ohne Anmeldung.
"""
import datetime as dt
import json
import sys
import urllib.request

BASE = "https://stac.marine.copernicus.eu/metadata/"


def _get(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60))


def published(product, dataset, get=_get):
    """„2027-01-02T04:25Z“; None, wenn es nicht zu erfahren ist: Dann zählt die App ab dem Herunterladen"""
    try:
        hrefs = [l["href"] for l in get(f"{BASE}{product}/product.stac.json")["links"] if l.get("rel") == "item" and l["href"].startswith(dataset + "_")]
        # mehrere Fassungen des Datensatzes: die jüngste („…_202311“)
        at = get(f"{BASE}{product}/{max(hrefs)}")["properties"]["admp_updated_data"]
        return dt.datetime.strptime(at[:16], "%Y-%m-%dT%H:%M").strftime("%Y-%m-%dT%H:%MZ")
    except Exception as e:
        print(f"::warning::{dataset}: Zeitpunkt der Veröffentlichung unbekannt ({e})", file=sys.stderr)
        return None
