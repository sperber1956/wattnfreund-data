"""
Sammelt Warnungen für die App (Lagebericht, „Bekanntmachungen für Seefahrer“, Ampel):

  Nautische Warnnachrichten
    BSH / Seewarndienst Emden – Nordsee und Ostsee (PDF, deutsch + englisch)
        https://www2.bsh.de/aktdat/nwn/nwn-nord.pdf, …/nwn-ost.pdf
    Dänemark – Søfartsstyrelsen, Niord (JSON, dänisch + englisch)
        https://niord.dma.dk/rest/public/v1/messages
    Schweden – Sjöfartsverket, Navigationsvarningar (Webseite, englisch + schwedisch)
        https://navvarn.sjofartsverket.se/en/Navigationsvarningar/
  Wetterwarnungen für Seegebiete
    Schweden – SMHI, Impact-based warnings (JSON, Wind auf See, mit Polygon)
        https://opendata-download-warnings.smhi.se/ibww/api/version/1/warning.json

Ausgabe (abwärtskompatibel – „text“ ist der Haupttext, deutsch wo vorhanden):
  {"updated": "...", "source": "...", "url": "...",
   "sources": [{"id": "bsh-nord", "name": "...", "url": "...", "updated": "...", "count": 12}, …],
   "warnings": [{"source": "bsh-nord|bsh-ost|dma|sma", "number": 582 | null, "id": "NW-123-26" | null,
                 "issued": "160500 utc okt 26" | null, "kind": "navtex|national|warning|notice",
                 "region": "...", "text": "...", "text_en": "..." | null, "text_da": … , "text_sv": …,
                 "positions": [[lat, lon], …]}],
   "sea_warnings": [{"source": "smhi", "event": "Wind at sea", "level": "YELLOW|ORANGE|RED",
                     "area": "...", "area_sv": "...", "text": "...", "text_sv": "...",
                     "start": "ISO", "end": "ISO", "polygons": [[[lat, lon], …], …]}]}
Fällt eine Quelle aus, bleibt sie leer – die übrigen werden trotzdem geschrieben.

Aufruf:  python fetch_warnings.py out/warnings.json
"""
import html
import io
import json
import re
import sys
import urllib.request

from pypdf import PdfReader

BSH = {"bsh-nord": ("https://www2.bsh.de/aktdat/nwn/nwn-nord.pdf", "BSH / Seewarndienst Emden – Nordsee"),
       "bsh-ost": ("https://www2.bsh.de/aktdat/nwn/nwn-ost.pdf", "BSH / Seewarndienst Emden – Ostsee")}
NIORD = "https://niord.dma.dk/rest/public/v1/messages?lang={lang}"
SMA = "https://navvarn.sjofartsverket.se/{lang}/Navigationsvarningar/"
SMHI = "https://opendata-download-warnings.smhi.se/ibww/api/version/1/warning.json"
UA = {"User-Agent": "wattnfreund-data (Revierdaten)"}

# 53-43n 007-14e  /  54-19,2n 005-44,2e  /  56-53,4N 012-29,0E
POS = re.compile(r"(\d{2})-(\d{2}(?:[,.]\d+)?)\s*n\s+(\d{3})-(\d{2}(?:[,.]\d+)?)\s*e", re.I)
STAMP = re.compile(r"^\d{6} utc (jan|feb|mar|mrz|apr|mai|may|jun|jul|aug|sep|okt|oct|nov|dez|dec) \d{2}$")


def get(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def positions(text):
    out = []
    for d1, m1, d2, m2 in POS.findall(text):
        lat = int(d1) + float(m1.replace(",", ".")) / 60
        lon = int(d2) + float(m2.replace(",", ".")) / 60
        out.append([round(lat, 5), round(lon, 5)])
    return out


def strip_html(s):
    s = re.sub(r"<br\s*/?>|</p>", "\n", s or "")
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


# ── BSH (PDF, deutsch und englisch) ──────────────────────────────────────────

def paragraphs(text):
    paras, cur = [], []
    for line in text.splitlines():
        line = line.strip()
        if line:
            cur.append(line)
        elif cur:
            paras.append(cur)
            cur = []
    if cur:
        paras.append(cur)
    return paras


def parse_bsh(text, source):
    warnings, english = [], {}
    national = False
    last_national = None
    for p in paragraphs(text):
        joined = " ".join(p)
        # Achtung: "-internationale verbreitung-" enthält ebenfalls "nationale verbreitung"
        if "-nationale verbreitung-" in joined:
            national = True
            continue
        if not national:
            if len(p) < 3:
                continue
            # Internationale Warnungen: Zeitstempel + „nautische warnnachricht nr.“ (deutsch)
            # bzw. „navigational warning no.“ (englisch, gleiche Nummer)
            if STAMP.match(p[0]) and p[1].startswith("nautische warnnachricht nr."):
                body = p[2:]
                if body[0].startswith("1. navtex"):   # Sammelmeldung „gültige Warnungen“
                    continue
                warnings.append({
                    "source": source, "number": int(re.search(r"nr\.\s*(\d+)", p[1]).group(1)), "id": None,
                    "issued": p[0], "kind": "navtex", "region": body[0].rstrip("."),
                    "text": " ".join(body[1:]), "text_en": None, "positions": positions(" ".join(body)),
                })
            elif p[1].startswith("navigational warning no."):
                body = p[2:]
                if not body[0].startswith("1. navtex"):
                    english[int(re.search(r"no\.\s*(\d+)", p[1]).group(1))] = " ".join(body)
        else:
            # Nationale Warnungen: deutscher Absatz, danach der englische
            if joined.startswith(("navigational warnings", "-local", "(also", "eom")) or \
               joined.startswith(("(empfang", "nautische warnnachrichten für")):
                continue
            if last_national is not None:
                last_national["text_en"] = joined.replace(" eom.", "").strip()
                last_national = None
                continue
            last_national = {
                "source": source, "number": None, "id": None, "issued": None, "kind": "national",
                "region": p[0].rstrip("."), "text": " ".join(p[1:]).replace(" eom.", "").strip(),
                "text_en": None, "positions": positions(joined),
            }
            warnings.append(last_national)
    for w in warnings:
        if w["number"] in english:
            w["text_en"] = english[w["number"]]
    return warnings


def fetch_bsh(source):
    url, name = BSH[source]
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(get(url))).pages)
    updated = re.search(r"aktualisiert:\s*([^\n]+?)\s*durch", text)
    return parse_bsh(text, source), {"id": source, "name": name, "url": url,
                                     "updated": updated.group(1).strip() if updated else None}


# ── Dänemark: Niord (JSON) ───────────────────────────────────────────────────

def niord_text(m):
    d = (m.get("descs") or [{}])[0]
    parts = []
    for part in m.get("parts") or []:
        for pd in part.get("descs") or []:
            t = strip_html(pd.get("details"))
            if t:
                parts.append(t)
    return d.get("title") or "", "\n".join(parts)


def niord_positions(m):
    pts = []
    def walk(c):
        if isinstance(c, (list, tuple)) and len(c) >= 2 and all(isinstance(x, (int, float)) for x in c[:2]):
            pts.append([round(c[1], 5), round(c[0], 5)])
        elif isinstance(c, (list, tuple)):
            for x in c:
                walk(x)
    for part in m.get("parts") or []:
        for f in ((part.get("geometry") or {}).get("features") or []):
            walk((f.get("geometry") or {}).get("coordinates"))
    # große Polygone ausdünnen – für die Abstandsprüfung reichen Eckpunkte
    step = max(1, len(pts) // 60)
    return pts[::step]


def fetch_dma():
    msgs = {}
    for lang in ("en", "da"):
        for m in json.loads(get(NIORD.format(lang=lang))):
            # Warnungen (lokal, Küste, Schießübungen) und vorübergehende Bekanntmachungen
            if m.get("mainType") != "NW" and m.get("type") not in ("TEMPORARY_NOTICE", "PRELIMINARY_NOTICE"):
                continue
            msgs.setdefault(m["id"], {})[lang] = m
    out = []
    for mid, by in msgs.items():
        m = by.get("en") or by.get("da")
        title_en, text_en = niord_text(by["en"]) if "en" in by else (None, None)
        title_da, text_da = niord_text(by["da"]) if "da" in by else (None, None)
        pos = niord_positions(m)
        if m.get("mainType") != "NW" and not pos:
            continue
        area = ((m.get("areas") or [{}])[0].get("descs") or [{}])[0].get("name") or "Danmark"
        out.append({
            "source": "dma", "number": m.get("number"), "id": m.get("shortId"),
            "issued": None, "kind": "warning" if m.get("mainType") == "NW" else "notice",
            "region": title_en or title_da or area,
            "text": text_en or text_da or "", "text_en": text_en, "text_da": text_da,
            "region_da": title_da, "positions": pos,
            "valid_from": m.get("publishDateFrom"), "valid_to": m.get("publishDateTo"),
        })
    return out, {"id": "dma", "name": "Søfartsstyrelsen (Danish Maritime Authority) – Niord",
                 "url": "https://niord.dma.dk", "updated": None}


# ── Schweden: Sjöfartsverket (Webseite) ──────────────────────────────────────

def parse_sma(page):
    """Je Seegebiet <h5>Gebiet</h5> und Absätze mit Zeit, Nummer und Text; gleiche Warnung in mehreren Gebieten"""
    out = {}
    for area, body in re.findall(r'<div id="display-area-\d+"[^>]*>\s*<h5>(.*?)</h5>(.*?)</div>', page, re.S):
        for stamp, number, text in re.findall(
                r"<p>\s*([^<]*?)\s*<br\s*/?>\s*<b>\s*(.*?)\s*</b>\s*<span[^>]*>(.*?)</span>", body, re.S):
            text = html.unescape(text).replace("\r", "").strip()
            number = re.sub(r"\s+", " ", html.unescape(number)).strip()
            w = out.setdefault(number, {"number": number, "issued": stamp.strip().lower(), "areas": [], "text": text})
            w["areas"].append(html.unescape(area).strip())
    return out


def sma_key(number, text):
    """Englische und schwedische Seite nummerieren gleich („SWEDISH NAV WARN 209/26“ = „SVENSK NAV VARN 209/26“)"""
    n = re.search(r"\d+/\d+", number)
    return (n.group() if n else number, tuple(map(tuple, positions(text))))


def fetch_sma():
    en = parse_sma(get(SMA.format(lang="en")).decode("utf-8"))
    try:
        sv = {sma_key(k, w["text"]): w for k, w in parse_sma(get(SMA.format(lang="sv")).decode("utf-8")).items()}
    except Exception:
        sv = {}
    out = []
    for number, w in en.items():
        s = sv.get(sma_key(number, w["text"]))
        lines = w["text"].splitlines()
        out.append({
            "source": "sma", "number": None, "id": number, "issued": w["issued"], "kind": "navtex",
            "region": lines[0].rstrip(".") if lines else ", ".join(w["areas"]),
            "text": " ".join(l.strip() for l in lines[1:]) or w["text"],
            "text_en": " ".join(l.strip() for l in lines[1:]) or w["text"],
            "text_sv": (" ".join(l.strip() for l in s["text"].splitlines()[1:]) or s["text"]) if s else None,
            "areas": w["areas"], "positions": positions(w["text"]),
        })
    return out, {"id": "sma", "name": "Sjöfartsverket – Navigational warnings",
                 "url": SMA.format(lang="en"), "updated": None}


# ── Schweden: SMHI-Warnungen für Seegebiete ──────────────────────────────────

def fetch_smhi():
    out = []
    for w in json.loads(get(SMHI)):
        ev = w.get("event") or {}
        if "SEA" not in (ev.get("code") or ""):
            continue
        for a in w.get("warningAreas") or []:
            geom = ((a.get("area") or {}).get("geometry")) or {}
            rings = geom.get("coordinates") or []
            if geom.get("type") == "Polygon":
                rings = [rings]
            polys = []
            for poly in rings:
                ring = poly[0] if poly else []
                step = max(1, len(ring) // 150)
                polys.append([[round(p[1], 4), round(p[0], 4)] for p in ring[::step]])
            texts = {d["title"]["code"]: d["text"] for d in a.get("descriptions") or [] if d.get("title")}
            inc = texts.get("INCIDENT") or {}
            desc = a.get("eventDescription") or {}
            out.append({
                "source": "smhi", "event": ev.get("en"), "event_sv": ev.get("sv"),
                "level": (a.get("warningLevel") or {}).get("code"),
                "area": (a.get("areaName") or {}).get("en"), "area_sv": (a.get("areaName") or {}).get("sv"),
                "title": desc.get("en"), "title_sv": desc.get("sv"),
                "text": inc.get("en"), "text_sv": inc.get("sv"),
                "start": a.get("approximateStart"), "end": a.get("approximateEnd"),
                "polygons": polys,
            })
    return out, {"id": "smhi", "name": "SMHI – warnings for sea areas", "url": SMHI, "updated": None}


def main(out_path):
    warnings, sea, sources = [], [], []
    for name, job in [("bsh-nord", lambda: fetch_bsh("bsh-nord")), ("bsh-ost", lambda: fetch_bsh("bsh-ost")),
                      ("dma", fetch_dma), ("sma", fetch_sma), ("smhi", fetch_smhi)]:
        try:
            items, info = job()
        except Exception as e:  # eine ausgefallene Quelle darf die anderen nicht verhindern
            print(f"{name}: nicht abrufbar ({e})", file=sys.stderr)
            continue
        info["count"] = len(items)
        sources.append(info)
        (sea if name == "smhi" else warnings).extend(items)
        print(f"{name}: {len(items)}")
    nord = next((s for s in sources if s["id"] == "bsh-nord"), None)
    payload = {
        "source": "Seewarndienst Emden / BSH, Søfartsstyrelsen, Sjöfartsverket, SMHI",
        "url": BSH["bsh-nord"][0],
        "updated": nord["updated"] if nord else None,
        "sources": sources,
        "warnings": warnings,
        "sea_warnings": sea,
    }
    with open(out_path, "w") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"{out_path}: {len(warnings)} Warnnachrichten, {len(sea)} Wetterwarnungen See")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "warnings.json")
