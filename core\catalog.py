from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd


PRODUCT_COLUMNS = [
    "artikelnummer", "bezeichnung", "warengruppe", "komponente", "einheit",
    "artikeltext", "mengenbasis", "faktor", "aktiv",
]


def _read_csv(path: Path, columns: list[str]) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=columns)
    try:
        frame = pd.read_csv(path, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except (UnicodeDecodeError, pd.errors.ParserError):
        frame = pd.read_csv(path, sep=",", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    for column in columns:
        if column not in frame.columns:
            frame[column] = ""
    return frame[columns]


def _active_rows(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    return frame[frame["aktiv"].str.strip().str.casefold().isin({"ja", "true", "1", "x"})]


def load_catalog(data_dir: Path) -> pd.DataFrame:
    products = _active_rows(_read_csv(data_dir / "daemmprodukte.csv", PRODUCT_COLUMNS))
    # The source Warengruppe is authoritative: TP/TPK are system plates; all other groups are under-insulation.
    groups = products["warengruppe"].astype(str).str.strip().str.upper()
    products = products.copy()
    products["komponente"] = "Unterdämmung"
    products.loc[groups.isin({"TP", "TPK"}), "komponente"] = "Systemplatte"
    return products


def _quantity(article: pd.Series, bases: dict[str, float], label: str, issues: list[str]) -> float | None:
    article_number = str(article.get("artikelnummer", "")).strip() or label
    if not str(article.get("bezeichnung", "")).strip() or not str(article.get("einheit", "")).strip():
        issues.append(f"{article_number}: Bezeichnung oder Einheit fehlt.")
        return None
    basis = str(article.get("mengenbasis", "")).strip().casefold()
    if basis not in bases:
        issues.append(f"{article_number}: unbekannte Mengenbasis '{basis}'.")
        return None
    factor_text = str(article.get("faktor", "")).strip()
    if not factor_text:
        issues.append(f"{article_number}: Mengenfaktor fehlt.")
        return None
    try:
        factor = float(factor_text.replace(",", "."))
    except ValueError:
        issues.append(f"{article_number}: Mengenfaktor ist ungültig.")
        return None
    if factor <= 0:
        issues.append(f"{article_number}: Mengenfaktor muss größer als 0 sein.")
        return None
    return bases[basis] * factor


def calculate_materials(
    result: dict[str, Any],
    selections: dict[str, dict[str, Any]],
    products: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    room_df = result["rooms"]
    circuit_df = result["circuits"]
    floor_summaries: list[dict[str, Any]] = []
    material_rows: list[dict[str, Any]] = []
    issues: list[str] = []

    floors = list(dict.fromkeys(room_df.get("Geschoss", pd.Series(dtype=str)).dropna().astype(str).tolist()))
    for floor in floors:
        floor_rooms = room_df[(room_df["Geschoss"].astype(str) == floor) & (room_df["Berechnungsstatus"] != "Nicht beheizt")]
        floor_circuits = circuit_df[circuit_df["Geschoss"].astype(str) == floor]
        floor_area = pd.to_numeric(floor_rooms["Fläche (m²)"], errors="coerce").sum()
        pipe_m = pd.to_numeric(floor_circuits["Rohransatz Fläche (m)"], errors="coerce").sum()
        nails = math.ceil(pipe_m * result["parameters"]["tackernadeln_pro_rohrmeter"])
        selection = selections.get(floor, {})
        plate_id = str(selection.get("systemplatte", "") or "")
        insulation_ids = [str(value) for value in selection.get("unterdaemmung", []) if str(value)]

        floor_summaries.append({
            "Geschoss": floor,
            "Systemplatte Artikelnummer": plate_id,
            "Unterdämmung Artikelnummern": ", ".join(insulation_ids),
            "Beheizte Fläche (m²)": floor_area,
            "Rohrlänge Ansatz (m)": pipe_m,
            "Tackernadeln (Stück)": nails,
            "Heizkreise": len(floor_circuits),
            "HKV": floor_circuits["HKV-Vorschlag"].nunique() if not floor_circuits.empty else 0,
        })

        if not plate_id:
            issues.append(f"{floor}: keine Systemplatte ausgewählt.")
        if not insulation_ids:
            issues.append(f"{floor}: keine Unterdämmung ausgewählt.")

        bases = {"bodenflaeche_m2": floor_area}
        selected_ids = [("Systemplatte", plate_id)] + [("Unterdämmung", item_id) for item_id in insulation_ids]
        for component, article_id in selected_ids:
            if not article_id:
                continue
            match = products[products["artikelnummer"].astype(str).str.strip() == article_id]
            if match.empty:
                issues.append(f"{floor}: Dämmartikel {article_id} wurde im aktiven Produktstamm nicht gefunden.")
                continue
            product = match.iloc[0]
            quantity = _quantity(product, bases, article_id, issues)
            if quantity is None:
                continue
            material_rows.append({
                "Geschoss": floor,
                "Komponente": component,
                "Warengruppe": product["warengruppe"],
                "Artikelnummer": article_id,
                "Bezeichnung": product["bezeichnung"],
                "Einheit": product["einheit"],
                "Artikeltext": product["artikeltext"],
                "Mengenbasis": product["mengenbasis"],
                "Basiswert": bases[str(product["mengenbasis"]).strip().casefold()],
                "Faktor": float(str(product["faktor"]).replace(",", ".")),
                "Menge": quantity,
            })

    material_df = pd.DataFrame(material_rows, columns=["Geschoss", "Komponente", "Warengruppe", "Artikelnummer", "Bezeichnung", "Einheit", "Artikeltext", "Mengenbasis", "Basiswert", "Faktor", "Menge"])
    floor_df = pd.DataFrame(floor_summaries)
    return floor_df, material_df, list(dict.fromkeys(issues))
