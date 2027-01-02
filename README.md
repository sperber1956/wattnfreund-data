# Daten für die App Vectimar

- Zweig `main`: aufbereitete Vorhersagen und Warnungen als JSON, die die App liest. Jeder Ladelauf ersetzt den ganzen Stand.
- Zweig `ladelauf`: die Programme, die diese Dateien erzeugen. Erzeugt, Änderungen gehen sonst verloren.

Es sind keine Nutzerdaten enthalten, und es kommen keine hierher. Die Daten sind nicht zur Navigation bestimmt, ohne Gewähr.

## Quellen

| Datei | Quelle |
|---|---|
| `currents*.json` | Bundesamt für Seeschifffahrt und Hydrographie (BSH), ersatzweise E.U. Copernicus Marine Service Information |
| `waves.json`, `waves_eu.json`, `wind*.json`, `rain*.json` | Deutscher Wetterdienst (DWD), Daten umgerechnet |
| `waves_med.json` | E.U. Copernicus Marine Service Information |
| `water_dmi.json` | Danmarks Meteorologiske Institut (DMI), CC BY 4.0, umgerechnet |
| `warnings.json` | BSH / Seewarndienst Emden, Søfartsstyrelsen, Sjöfartsverket, SMHI (CC BY 4.0) |

Die Programme stehen hier zum Nachlesen und für den Lauf, ohne weitere Lizenz.
