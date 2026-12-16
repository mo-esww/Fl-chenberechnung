from __future__ import annotations

import math
import re
from typing import Any

import pandas as pd


def _is_heated(value: Any) -> bool:
    text = str(value or "").strip().casefold()
    return text not in {"nein", "nicht beheizt", "unbeheizt", "entfällt", "entfaellt"}


def _is_bath(name: Any) -> bool:
    text = str(name or "").casefold()
    return any(token in text for token in ("bad", "dusche", "dusch", "wellness"))


def _floor_code(floor: str) -> str:
    numbered_upper_floor = re.match(r"(\d+)\.\s*Obergeschoss", floor, re.I)
    if numbered_upper_floor:
        return f"OG{numbered_upper_floor.group(1)}"
    return {"Erdgeschoss": "EG", "Obergeschoss": "OG", "Dachgeschoss": "DG", "Untergeschoss": "UG"}.get(floor, "XX")


def calculate(rooms: pd.DataFrame, parameters: dict[str, Any]) -> dict[str, Any]:
    pipe_size = str(parameters.get("pipe_size", "16 x 2 mm"))
    spacing_bath = int(parameters.get("spacing_bath_mm", 100))
    spacing_other = int(parameters.get("spacing_other_mm", 150))
    max_length = float(parameters.get("max_circuit_m", 125))
    max_circuits = int(parameters.get("max_circuits_per_manifold", 15))
    tacker_per_pipe_m = float(parameters.get("tackernadeln_pro_rohrmeter", 4))

    cleaned = rooms.copy()
    if "Fläche (m²)" not in cleaned:
        cleaned["Fläche (m²)"] = pd.Series(dtype=float)
    cleaned["Fläche (m²)"] = pd.to_numeric(cleaned["Fläche (m²)"], errors="coerce")
    if "Geschoss" not in cleaned:
        cleaned["Geschoss"] = "Geschoss unklar"
    if "Raumbezeichnung" not in cleaned:
        cleaned["Raumbezeichnung"] = "Raum prüfen"
    if "Heizstatus" not in cleaned:
        cleaned["Heizstatus"] = "Prüfen"

    room_results: list[dict[str, Any]] = []
    circuit_rows: list[dict[str, Any]] = []
    issues: list[str] = []

    for floor, floor_rooms in cleaned.groupby("Geschoss", sort=False, dropna=False):
        floor_label = str(floor) if pd.notna(floor) else "Geschoss unklar"
        floor_code = _floor_code(floor_label)
        manifold_number = 1
        manifold_count = 0
        floor_circuit_number = 0

        for index, row in floor_rooms.iterrows():
            name = str(row.get("Raumbezeichnung", "Raum prüfen") or "Raum prüfen")
            room_id = str(row.get("Raum-ID", "") or f"{floor_code}-R{len(room_results) + 1:02d}")
            status = str(row.get("Heizstatus", "Prüfen") or "Prüfen")
            area = row.get("Fläche (m²)")
            spacing = spacing_bath if _is_bath(name) else spacing_other
            if not _is_heated(status):
                room_results.append({**row.to_dict(), "Raum-ID": room_id, "Verlegeabstand (mm)": spacing,
                                     "Rohransatz Fläche (m)": 0.0, "Kreise Vorschlag": 0, "HKV-Vorschlag": "",
                                     "Berechnungsstatus": "Nicht beheizt"})
                continue
            if pd.isna(area) or float(area) <= 0:
                issues.append(f"{room_id} / {name}: gültige Fläche fehlt; kein Heizkreis berechnet.")
                room_results.append({**row.to_dict(), "Raum-ID": room_id, "Verlegeabstand (mm)": spacing,
                                     "Rohransatz Fläche (m)": None, "Kreise Vorschlag": None, "HKV-Vorschlag": "",
                                     "Berechnungsstatus": "Fläche fehlt"})
                continue

            area = float(area)
            pipe_m = area * 1000 / spacing
            count = max(1, math.ceil(pipe_m / max_length))
            if status.casefold() == "prüfen":
                issues.append(f"{room_id} / {name}: Heizstatus prüfen.")
            if not str(row.get("Raumnummer", "") or "").strip():
                # Missing room numbers are common; leave them editable and do not duplicate notices.
                pass

            # Keep all circuits for a room on one manifold where capacity allows.
            if manifold_count and manifold_count + count > max_circuits:
                manifold_number += 1
                manifold_count = 0

            room_manifolds: list[str] = []
            for circuit_index in range(1, count + 1):
                if manifold_count >= max_circuits:
                    manifold_number += 1
                    manifold_count = 0
                floor_circuit_number += 1
                manifold_count += 1
                hkv = f"{floor_label} HKV {manifold_number}"
                room_manifolds.append(hkv)
                circuit_area = area / count
                circuit_pipe = circuit_area * 1000 / spacing
                circuit_rows.append(
                    {
                        "Heizkreis-ID": f"{floor_code}-HK{floor_circuit_number:02d}",
                        "Geschoss": floor_label,
                        "HKV-Vorschlag": hkv,
                        "Raum-ID": room_id,
                        "Raumnummer": str(row.get("Raumnummer", "") or ""),
                        "Raum": name,
                        "Fläche Anteil (m²)": circuit_area,
                        "Verlegeabstand (mm)": spacing,
                        "Rohransatz Fläche (m)": circuit_pipe,
                        "Anschlussweg (m)": None,
                        "Länge inkl. Anschlussweg (m)": None,
                        "Max. Kreislänge (m)": max_length,
                        "Status": "Anschlussweg fehlt – vor Ausführung prüfen",
                    }
                )
            room_results.append({**row.to_dict(), "Raum-ID": room_id, "Verlegeabstand (mm)": spacing,
                                 "Rohransatz Fläche (m)": pipe_m, "Kreise Vorschlag": count,
                                 "HKV-Vorschlag": ", ".join(dict.fromkeys(room_manifolds)),
                                 "Berechnungsstatus": "Überschlag – Anschlusswege offen"})

    room_df = pd.DataFrame(room_results)
    circuit_df = pd.DataFrame(circuit_rows)
    if not circuit_df.empty:
        manifold_summary = (
            circuit_df.groupby(["Geschoss", "HKV-Vorschlag"], as_index=False)
            .agg(**{"Heizkreise": ("Heizkreis-ID", "count"), "Rohransatz (m)": ("Rohransatz Fläche (m)", "sum")})
        )
        over_limit = manifold_summary[manifold_summary["Heizkreise"] > max_circuits]
        for _, row in over_limit.iterrows():
            issues.append(f"{row['HKV-Vorschlag']}: Vorschlag überschreitet die Grenze von {max_circuits} Heizkreisen.")
    else:
        manifold_summary = pd.DataFrame(columns=["Geschoss", "HKV-Vorschlag", "Heizkreise", "Rohransatz (m)"])

    issues.append("Heizkreislängen sind Flächenansätze ohne Anschlusswege; Verlegung und Hydraulik müssen fachlich geprüft werden.")
    issues.append("HKV-Gruppierung folgt der Raumlisten-Reihenfolge, da die räumliche Lage/Leitungswege nicht automatisch sicher erkannt werden.")
    return {
        "rooms": room_df,
        "circuits": circuit_df,
        "manifolds": manifold_summary,
        "issues": list(dict.fromkeys(issues)),
        "parameters": {"pipe_size": pipe_size, "spacing_bath_mm": spacing_bath,
                       "spacing_other_mm": spacing_other, "max_circuit_m": max_length,
                       "max_circuits_per_manifold": max_circuits,
                       "tackernadeln_pro_rohrmeter": tacker_per_pipe_m},
    }
