# FBH Planaufmaß

Streamlit-Prototyp für den internen Ablauf: PDF-Grundrisse hochladen, erkannte Raumflächen kontrollieren, pro Geschoss Systemplatte und Unterdämmung getrennt auswählen und ein Excel-Arbeitspaket herunterladen. Rohr wird nur als Länge und Tackernadeln als Stückzahl ausgegeben, jeweils ohne Artikelnummer.

Das ESW-Logo und die daraus übernommenen Farben (Türkis `#25B8C5`, Hellgrau `#CAD3D7`, Dunkelgrau `#706F6F`) liegen in `assets/` und `.streamlit/config.toml`.

## Lokal starten

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

## Übernommene Dämmprodukte

`data/daemmprodukte.csv` enthält 76 Einträge aus der gelieferten Arbeitsmappe. Die Zuordnung ist:

- Warengruppen `TP` und `TPK` → Dropdown **Systemplatte**.
- Alle übrigen Warengruppen aus der Liste (`EPS`, `PUR`) → Mehrfachauswahl **Unterdämmung**. So können bei Bedarf mehrere Dämmlagen gewählt werden.

Die Quelleinheit aller 76 Produkte ist `qm`. Daher ist der hinterlegte Faktor für die Flächenberechnung 1 m² Produkt je m² beheizter Bodenfläche. Die Mengen werden geschossweise berechnet; eine Verschnitt-/Bestellreserve ist nicht ergänzt. Die Quelldatei enthielt außerdem `VKNETTO`; diese Preisspalte wurde bewusst nicht in die App-Stammdaten übernommen.

### `daemmprodukte.csv`

Eine Zeile pro Systemplatte oder Unterdämmprodukt:

| Feld | Inhalt |
| --- | --- |
| `artikelnummer` | Artikelnummer |
| `bezeichnung` | Artikelbezeichnung |
| `warengruppe` | Quell-Warengruppe, z. B. `TP`, `TPK`, `EPS`, `PUR` |
| `komponente` | `Systemplatte` oder `Unterdämmung` |
| `einheit` | Artikelausgabe, aus der Quelle derzeit `qm` |
| `artikeltext` | Technische Notiz / Verpackungsangabe aus dem Quellblatt |
| `mengenbasis` | `bodenflaeche_m2`, `rohr_m` oder `heizkreise` |
| `faktor` | Verbrauch pro Einheit der Mengenbasis |
| `aktiv` | `ja` oder `nein` |

Rohrlänge und Tackernadelbedarf werden ohne Artikelstamm ermittelt. Die Tackernadelmenge beträgt 4 Stück je Meter des Rohransatzes und wird je Geschoss auf ganze Stück aufgerundet. Anschlusswege zum Heizkreisverteiler sind im Rohransatz nicht enthalten.

## GitHub und Streamlit Community Cloud

1. `streamlit-app` als GitHub-Repository anlegen. Öffentlich ist möglich, wenn alle enthaltenen Stammdaten und Projektdateien öffentlich sein dürfen; andernfalls privat.
2. In Streamlit Community Cloud das Repository, den Branch und `app.py` als Einstiegspunkt wählen.
3. Den App-Zugriff separat auf privat stellen und nur die Mitarbeiter einladen, die Pläne verarbeiten dürfen.
4. Für Stammdatenänderungen die CSV-Dateien im Repository aktualisieren; die App übernimmt Änderungen beim nächsten Deployment.

Community Cloud kann Apps privat schalten und den Zugriff auf eingeladene Personen begrenzen. Die Plattform hostet Apps derzeit in den USA. Prüft deshalb vor dem Einsatz mit echten Bauherren-/Projektplänen eure betrieblichen Datenschutz- und Hostingvorgaben. Falls EU-Hosting erforderlich ist, lässt sich die App mit dem beigefügten `Dockerfile` auf einer freigegebenen EU-Umgebung betreiben. Die PDF-Dateien selbst werden von diesem Prototyp nicht in eine Datenbank oder Projektdatei geschrieben.

### Docker-Start

Im Projektordner:

```powershell
docker build -t fbh-planaufmass .
docker run --rm -p 8501:8501 fbh-planaufmass
```

Dann lokal `http://localhost:8501` öffnen. Für den Mitarbeitereinsatz muss der Server über eine abgesicherte interne Netzwerk-/Authentifizierungslösung erreichbar sein.

## Grenzen des aktuellen Prototyps

- Die Texterkennung liest durchsuchbaren PDF-Text und einfache Raumflächen mit `m²`/`m2`/`qm`. Sie erkennt keine Raumgeometrie, Maßstäbe, Raumbegrenzungen oder gescannten Pläne ohne vorgelagerte OCR.
- Importierte Raumwerte und Heizstatus müssen am Plan geprüft und in der Tabelle korrigiert werden.
- Heizkreise basieren überschlägig auf Fläche und Verlegeabstand. Anschlusswege, hydraulischer Abgleich, Wärmebedarf und Verlegeverlauf sind nicht enthalten.
- Die HKV-Gruppierung folgt derzeit der Reihenfolge der Raumliste und der 15-Kreis-Grenze. Eine räumliche Optimierung braucht belastbare Plan-Geometrie und HKV-Positionen.
- Die Dämmstoffmengen verwenden die beheizte Bodenfläche ohne Verschnittreserve; Bestellmengen auf Verpackungseinheiten werden noch nicht aufgerundet.
- Die Tackernadelmenge ist ein Ansatz von 4 Stück je Meter berechnetem Rohr; sie wird aus der Rohrlänge ohne Anschlusswege abgeleitet.
- Der Excel-Export ist ein bearbeitbares Arbeitspaket für die weitere Planung, keine geprüfte Ausführungsplanung.
