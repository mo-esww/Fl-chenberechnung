from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st

from core.calculator import calculate
from core.catalog import calculate_materials, load_catalog
from core.exporter import build_workbook
from core.plan_reader import read_uploaded_pdf, render_debug_page


APP_DIR = Path(__file__).parent
PARSER_VERSION = "position-v16-match-overlay"
DATA_DIR = APP_DIR / "data"
LOGO_PATH = APP_DIR / "assets" / "logo_esw.png"
ROOM_COLUMNS = ["Geschoss", "Raum-ID", "Raumbezeichnung", "Raumnummer", "Fläche (m²)", "Heizstatus", "Datei", "PDF-Seite", "Prüfhinweis"]
HEAT_STATUSES = ["Prüfen", "Ja", "Nein"]


def _floor_prefix(floor: str) -> str:
    numbered = re.match(r"(\d+)\.\s*Obergeschoss", floor, re.I)
    if numbered:
        return f"OG{numbered.group(1)}"
    return {"Erdgeschoss": "EG", "Obergeschoss": "OG", "Dachgeschoss": "DG", "Untergeschoss": "UG"}.get(floor, "XX")


st.set_page_config(page_title="FBH Planaufmaß", page_icon="📐", layout="wide")
logo_col, title_col = st.columns([1.25, 2.4])
with logo_col:
    st.image(str(LOGO_PATH), width=390)
with title_col:
    st.title("Fußbodenheizung · Planaufmaß")
    st.caption("PDF hochladen → Raumliste prüfen → Dämmaufbau je Geschoss wählen → Excel-Arbeitspaket herunterladen")

with st.sidebar:
    st.header("Berechnungsparameter")
    try:
        params = json.loads((DATA_DIR / "parameter.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        params = {"pipe_size": "16 x 2 mm", "spacing_bath_mm": 100, "spacing_other_mm": 150,
                  "max_circuit_m": 125, "max_circuits_per_manifold": 15,
                  "tackernadeln_pro_rohrmeter": 4}
    st.write(f"Rohr: **{params['pipe_size']}**")
    st.write(f"Verlegeabstand: Bad **{params['spacing_bath_mm']} mm**, übrige Räume **{params['spacing_other_mm']} mm**")
    st.write(f"Grenzen: **{params['max_circuit_m']} m** je Kreis · **{params['max_circuits_per_manifold']} Kreise** je HKV")
    st.write(f"Tackernadeln: **{params['tackernadeln_pro_rohrmeter']} je m Rohr**")
    st.caption("Die Werte sind als Projektvorgaben in data/parameter.json hinterlegt.")

uploads = st.file_uploader("Grundriss-PDF(s) hochladen", type=["pdf"], accept_multiple_files=True)
if not uploads:
    st.info("Lade ein oder mehrere PDF-Pläne hoch. Die Dateien werden für die Berechnung im Arbeitsspeicher verarbeitet.")
    st.stop()

upload_payloads = [(file.name, file.getvalue()) for file in uploads]
st.caption("PDF-Texterkennung: Raumname und Fläche werden anhand ihrer Position zugeordnet.")
signature_hash = hashlib.sha256()
signature_hash.update(PARSER_VERSION.encode("ascii"))
for filename, payload in upload_payloads:
    signature_hash.update(filename.encode("utf-8"))
    signature_hash.update(payload)
signature = signature_hash.hexdigest()[:16]
if st.session_state.get("upload_signature") != signature:
    parsed_rows: list[dict] = []
    parse_messages: list[str] = []
    debug_pages: list[dict] = []
    for filename, payload in upload_payloads:
        result = read_uploaded_pdf(filename, payload)
        parsed_rows.extend(result["rows"])
        parse_messages.extend(result["messages"])
        debug_pages.extend(result.get("debug_pages", []))
    floor_room_numbers: Counter[str] = Counter()
    for row in parsed_rows:
        if not row.get("Raum-ID"):
            floor_prefix = _floor_prefix(str(row.get("Geschoss", "XX")))
            floor_room_numbers[floor_prefix] += 1
            row["Raum-ID"] = f"{floor_prefix}-R{floor_room_numbers[floor_prefix]:02d}"
    st.session_state["upload_signature"] = signature
    st.session_state["parsed_rows"] = parsed_rows
    st.session_state["parse_messages"] = parse_messages
    st.session_state["debug_pages"] = debug_pages

for message in st.session_state.get("parse_messages", []):
    st.warning(message)

if not st.session_state.get("parsed_rows"):
    st.warning("Es wurden keine Raumflächen erkannt. Ergänze die Raumliste unten manuell; gescannte Pläne brauchen vorab OCR.")

initial_rooms = pd.DataFrame(st.session_state.get("parsed_rows", []), columns=ROOM_COLUMNS)
unassigned_names = int(initial_rooms["Raumbezeichnung"].eq("Raum prüfen").sum()) if not initial_rooms.empty else 0
if unassigned_names:
    st.warning(
        f"{unassigned_names} von {len(initial_rooms)} erkannten Raumflächen haben keinen sicheren Raumnamen. "
        "Diese Zeilen sind als ‚Raum prüfen‘ markiert und sollten am Plan abgeglichen werden."
    )

debug_pages = st.session_state.get("debug_pages", [])
if debug_pages:
    with st.expander("Erkennung direkt am Plan prüfen"):
        st.caption("Türkis markiert eine gefundene Fläche, Grün den zugeordneten Namen und Rot eine Fläche ohne Namen.")
        page_index = st.selectbox(
            "PDF-Seite",
            options=list(range(len(debug_pages))),
            format_func=lambda index: (
                f"{debug_pages[index]['Datei']} · Seite {debug_pages[index]['PDF-Seite']} · "
                f"{len(debug_pages[index]['annotations'])} Flächen"
            ),
            key=f"debug_page_{signature}",
        )
        show_overlay = st.checkbox("Markierungen einblenden", key=f"debug_overlay_{signature}")
        selected_debug_page = debug_pages[page_index]
        if show_overlay:
            source_pdf = next(
                (
                    payload
                    for filename, payload in upload_payloads
                    if Path(filename).name == selected_debug_page["Datei"]
                ),
                None,
            )
            if source_pdf is None:
                st.error("Die hochgeladene PDF-Seite ist in dieser Sitzung nicht mehr verfügbar.")
            else:
                try:
                    preview = render_debug_page(
                        source_pdf,
                        int(selected_debug_page["PDF-Seite"]),
                        selected_debug_page["annotations"],
                    )
                    st.image(preview, width="stretch")
                    page_pairs = [
                        {
                            "Raumvorschlag": annotation["name"],
                            "Fläche (m²)": annotation["area"],
                            "Zuordnung": "Name zugeordnet" if annotation["label_bbox"] else "Name prüfen",
                        }
                        for annotation in selected_debug_page["annotations"]
                    ]
                    if page_pairs:
                        st.dataframe(pd.DataFrame(page_pairs), width="stretch", hide_index=True)
                except Exception as exc:  # noqa: BLE001 - surfaced as a user-facing preview issue
                    st.error(f"PDF-Vorschau konnte nicht gerendert werden ({exc}).")

edited_rooms = st.data_editor(
    initial_rooms,
    key=f"room_editor_{signature}",
    num_rows="dynamic",
    width="stretch",
    hide_index=True,
    column_config={
        "Geschoss": st.column_config.TextColumn("Geschoss", required=True),
        "Raum-ID": st.column_config.TextColumn("Raum-ID"),
        "Raumbezeichnung": st.column_config.TextColumn("Raumbezeichnung", required=True),
        "Raumnummer": st.column_config.TextColumn("Raumnummer"),
        "Fläche (m²)": st.column_config.NumberColumn("Fläche (m²)", min_value=0.0, step=0.1, format="%.2f", required=True),
        "Heizstatus": st.column_config.SelectboxColumn("Heizstatus", options=HEAT_STATUSES, required=True),
        "Datei": st.column_config.TextColumn("PDF-Datei"),
        "PDF-Seite": st.column_config.NumberColumn("PDF-Seite", min_value=1, step=1),
        "Prüfhinweis": st.column_config.TextColumn("Importhinweis", width="large"),
    },
)
edited_rooms = edited_rooms.dropna(how="all").copy()
if edited_rooms.empty:
    st.info("Füge mindestens einen Raum in der Tabelle hinzu, um die Berechnung aufzubauen.")
    st.stop()
for col in ROOM_COLUMNS:
    if col not in edited_rooms:
        edited_rooms[col] = ""
edited_rooms["Geschoss"] = edited_rooms["Geschoss"].fillna("Geschoss unklar").astype(str)
edited_rooms["Raumbezeichnung"] = edited_rooms["Raumbezeichnung"].fillna("Raum prüfen").astype(str)
edited_rooms["Heizstatus"] = edited_rooms["Heizstatus"].fillna("Prüfen").astype(str)
edited_rooms["Fläche (m²)"] = pd.to_numeric(edited_rooms["Fläche (m²)"], errors="coerce")
room_id_numbers: dict[str, int] = {}
for room_id in edited_rooms["Raum-ID"].fillna("").astype(str):
    match = re.match(r"(?P<prefix>[^-]+)-R(?P<number>\d+)$", room_id.strip())
    if match:
        prefix = match.group("prefix")
        room_id_numbers[prefix] = max(room_id_numbers.get(prefix, 0), int(match.group("number")))
for index, row in edited_rooms.iterrows():
    if not str(row.get("Raum-ID", "") or "").strip():
        floor_prefix = _floor_prefix(str(row["Geschoss"]))
        room_id_numbers[floor_prefix] = room_id_numbers.get(floor_prefix, 0) + 1
        edited_rooms.at[index, "Raum-ID"] = f"{floor_prefix}-R{room_id_numbers[floor_prefix]:02d}"

products = load_catalog(DATA_DIR)
floors = list(dict.fromkeys(edited_rooms["Geschoss"].dropna().astype(str).tolist()))
warengruppen = products["warengruppe"].astype(str).str.strip().str.upper()
plate_products = products[warengruppen.isin({"TP", "TPK"})]
under_products = products[~warengruppen.isin({"TP", "TPK"})]
product_labels = {
    str(row["artikelnummer"]): f"{row['artikelnummer']} · {row['bezeichnung']} [{row['warengruppe']}]"
    for _, row in products.iterrows()
}
plate_options = {"": "— Systemplatte auswählen —", **{key: product_labels[key] for key in plate_products["artikelnummer"].astype(str)}}
under_options = {str(row["artikelnummer"]): product_labels[str(row["artikelnummer"])] for _, row in under_products.iterrows()}

st.subheader("Dämmungsaufbau je Geschoss")
st.caption("Warengruppen TP und TPK werden als Systemplatten angeboten; EPS, PUR und weitere Gruppen als Unterdämmung.")
selections: dict[str, dict[str, object]] = {}
if plate_products.empty or under_products.empty:
    st.warning("Systemplatten und Unterdämmungen brauchen aktive Einträge in data/daemmprodukte.csv.")
for floor in floors:
    with st.container(border=True):
        st.markdown(f"**{floor}**")
        plate_col, under_col = st.columns(2)
        plate_id = plate_col.selectbox(
            "Systemplatte · TP / TPK",
            options=list(plate_options.keys()),
            format_func=lambda value, options=plate_options: options[value],
            key=f"system_plate_{floor}",
        )
        under_ids = under_col.multiselect(
            "Unterdämmung · eine oder mehrere Lagen",
            options=list(under_options.keys()),
            format_func=lambda value, options=under_options: options[value],
            key=f"under_insulation_{floor}",
        )
        selections[floor] = {"systemplatte": plate_id, "unterdaemmung": under_ids}

st.subheader("Überschlägige Heizkreisauslegung")
result = calculate(edited_rooms, params)
floor_summary, material_df, catalog_issues = calculate_materials(result, selections, products)

total_area = pd.to_numeric(result["rooms"].get("Fläche (m²)", pd.Series(dtype=float)), errors="coerce").sum()
total_pipe = pd.to_numeric(result["circuits"].get("Rohransatz Fläche (m)", pd.Series(dtype=float)), errors="coerce").sum()
col1, col2, col3, col4 = st.columns(4)
col1.metric("Raumfläche eingetragen", f"{total_area:,.1f} m²".replace(",", "X").replace(".", ",").replace("X", "."))
col2.metric("Rohransatz ohne Wege", f"{total_pipe:,.0f} m".replace(",", "."))
col3.metric("Heizkreise", len(result["circuits"]))
col4.metric("HKV-Vorschlag", result["circuits"]["HKV-Vorschlag"].nunique() if not result["circuits"].empty else 0)

tab_rooms, tab_circuits, tab_materials, tab_review = st.tabs(["Räume", "Heizkreise / HKV", "Material", "Prüfpunkte"])
with tab_rooms:
    st.dataframe(result["rooms"], width="stretch", hide_index=True)
with tab_circuits:
    if result["circuits"].empty:
        st.info("Noch keine Heizkreise berechenbar. Prüfe Heizstatus und Flächen.")
    else:
        st.dataframe(result["manifolds"], width="stretch", hide_index=True)
        st.dataframe(result["circuits"], width="stretch", hide_index=True)
with tab_materials:
    st.markdown("**Rohr und Befestigung**")
    pipe_nails = floor_summary[["Geschoss", "Rohrlänge Ansatz (m)", "Tackernadeln (Stück)"]].copy()
    st.dataframe(pipe_nails, width="stretch", hide_index=True)
    st.caption("Rohr wird nur als Länge und Tackernadeln nur als Stückzahl ausgegeben; ohne Artikelnummer. Ansatz: 4 Tackernadeln je Rohrmeter.")
    st.markdown("**Systemplatte und Unterdämmung**")
    if material_df.empty:
        st.warning("Noch keine Dämmstoffmengen berechnet. Wähle pro Geschoss Systemplatte und Unterdämmung.")
    else:
        st.dataframe(material_df, width="stretch", hide_index=True)
with tab_review:
    all_issues = list(dict.fromkeys([*result["issues"], *catalog_issues]))
    for issue in all_issues:
        st.warning(issue)

if selections and any(not value.get("systemplatte") or not value.get("unterdaemmung") for value in selections.values()):
    st.warning("Für mindestens ein Geschoss fehlt eine Systemplatte oder Unterdämmung. Die Excel-Datei führt den Aufbau getrennt auf und markiert die Auswahl als offen.")

workbook_bytes = build_workbook(result, floor_summary, material_df, selections, product_labels, catalog_issues)
st.download_button(
    "Excel-Arbeitspaket herunterladen",
    data=workbook_bytes,
    file_name="fbh_planaufmass.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    type="primary",
)

with st.expander("Stammdaten-Vorlagen herunterladen"):
    filename, label = "daemmprodukte.csv", "Dämmprodukte-Stammdaten"
    path = DATA_DIR / filename
    st.download_button(label, data=path.read_bytes(), file_name=filename, mime="text/csv", key=f"download_{filename}")
