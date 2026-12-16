from __future__ import annotations

from io import BytesIO
from typing import Any

import pandas as pd


def build_workbook(
    result: dict[str, Any],
    floor_summary: pd.DataFrame,
    materials: pd.DataFrame,
    selections: dict[str, dict[str, Any]],
    product_labels: dict[str, str],
    catalog_issues: list[str],
) -> bytes:
    buffer = BytesIO()
    issues = list(dict.fromkeys([*result["issues"], *catalog_issues]))
    summary = pd.DataFrame(
        [
            ["Ermittelte Raumfläche", pd.to_numeric(result["rooms"].get("Fläche (m²)", pd.Series(dtype=float)), errors="coerce").sum(), "m²", "Plantext-Kandidaten; manuell zu prüfen"],
            ["Rohransatz Fläche", pd.to_numeric(result["circuits"].get("Rohransatz Fläche (m)", pd.Series(dtype=float)), errors="coerce").sum(), "m", "ohne Anschlusswege"],
            ["Tackernadeln", floor_summary["Tackernadeln (Stück)"].sum() if "Tackernadeln (Stück)" in floor_summary else 0, "Stück", "4 je m Rohr, auf ganze Stück aufgerundet"],
            ["Heizkreise Vorschlag", len(result["circuits"]), "Stück", "Überschlag nach Kreisgrenze"],
            ["HKV Vorschlag", result["circuits"]["HKV-Vorschlag"].nunique() if not result["circuits"].empty else 0, "Stück", "je Geschoss gruppiert"],
            ["Rohrdimension", result["parameters"]["pipe_size"], "", "Vorgabe"],
            ["Berechnungsstand", "Vorplanung", "", "Plan, Flächen und Leitungswege fachlich prüfen"],
        ],
        columns=["Kennzahl", "Wert", "Einheit", "Hinweis"],
    )
    setup_rows = []
    for floor, choice in selections.items():
        plate_id = str(choice.get("systemplatte", "") or "")
        under_ids = [str(value) for value in choice.get("unterdaemmung", []) if str(value)]
        setup_rows.append({
            "Geschoss": floor,
            "Systemplatte Artikelnummer": plate_id,
            "Systemplatte": product_labels.get(plate_id, "Nicht ausgewählt"),
            "Unterdämmung Artikelnummern": ", ".join(under_ids),
            "Unterdämmung": " | ".join(product_labels.get(item, item) for item in under_ids) or "Nicht ausgewählt",
        })
    setup = pd.DataFrame(setup_rows)
    issue_df = pd.DataFrame({"Offener Prüfpunkt": issues or ["Keine offenen Prüfpunkte gemeldet."]})
    material_totals = (
        materials.groupby(["Komponente", "Warengruppe", "Artikelnummer", "Bezeichnung", "Einheit"], as_index=False, dropna=False)
        .agg(**{"Gesamtmenge": ("Menge", "sum")})
        if not materials.empty
        else pd.DataFrame(columns=["Komponente", "Warengruppe", "Artikelnummer", "Bezeichnung", "Einheit", "Gesamtmenge"])
    )
    pipe_nails = floor_summary[["Geschoss", "Rohrlänge Ansatz (m)", "Tackernadeln (Stück)"]].copy()
    if not pipe_nails.empty:
        pipe_nails.loc[len(pipe_nails)] = [
            "GESAMT",
            pipe_nails["Rohrlänge Ansatz (m)"].sum(),
            pipe_nails["Tackernadeln (Stück)"].sum(),
        ]
    parameters = pd.DataFrame(
        [
            ["Rohrdimension", result["parameters"]["pipe_size"], ""],
            ["Verlegeabstand Bad", result["parameters"]["spacing_bath_mm"], "mm"],
            ["Verlegeabstand übrige Räume", result["parameters"]["spacing_other_mm"], "mm"],
            ["Maximale Kreislänge", result["parameters"]["max_circuit_m"], "m; Flächenansatz ohne Anschlussweg"],
            ["Maximale Heizkreise je HKV", result["parameters"]["max_circuits_per_manifold"], "Stück"],
            ["Tackernadeln je Rohrmeter", result["parameters"]["tackernadeln_pro_rohrmeter"], "Stück/m; Stückzahl aufgerundet"],
        ],
        columns=["Parameter", "Wert", "Einheit / Hinweis"],
    )

    material_columns = ["Geschoss", "Komponente", "Warengruppe", "Artikelnummer", "Bezeichnung", "Einheit", "Artikeltext", "Mengenbasis", "Basiswert", "Faktor", "Menge"]
    sheets = {
        "Übersicht": summary,
        "Geschosse": floor_summary,
        "Räume": result["rooms"],
        "Heizkreise": result["circuits"],
        "Material je Geschoss": materials if not materials.empty else pd.DataFrame(columns=material_columns),
        "Material Gesamt": material_totals,
        "Rohr + Tackernadeln": pipe_nails,
        "Dämmung je Geschoss": setup,
        "Prüfpunkte": issue_df,
        "Parameter": parameters,
    }
    with pd.ExcelWriter(buffer, engine="xlsxwriter") as writer:
        workbook = writer.book
        header_format = workbook.add_format({"bold": True, "font_color": "white", "bg_color": "#25B8C5", "text_wrap": True, "valign": "vcenter"})
        title_format = workbook.add_format({"bold": True, "font_size": 15, "font_color": "#706F6F"})
        number_format = workbook.add_format({"num_format": "0.00"})
        for sheet_name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=sheet_name, index=False, startrow=2)
            sheet = writer.sheets[sheet_name]
            sheet.hide_gridlines(2)
            sheet.write(0, 0, f"Fußbodenheizung – {sheet_name}", title_format)
            sheet.freeze_panes(3, 0)
            sheet.autofilter(2, 0, max(2, len(frame) + 2), max(0, len(frame.columns) - 1))
            sheet.set_row(2, 32, header_format)
            for col_index, column in enumerate(frame.columns):
                values = [str(column)] + [str(value) for value in frame[column].head(100).tolist() if value is not None]
                width = min(max(max((len(value) for value in values), default=12) + 2, 12), 42)
                sheet.set_column(col_index, col_index, width)
                if pd.api.types.is_numeric_dtype(frame[column]):
                    sheet.set_column(col_index, col_index, width, number_format)
            if sheet_name in {"Räume", "Heizkreise", "Prüfpunkte"}:
                sheet.set_default_row(24)
    return buffer.getvalue()
