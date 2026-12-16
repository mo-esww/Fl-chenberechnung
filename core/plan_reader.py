from __future__ import annotations

import re
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

import pdfplumber


FLOOR_PATTERNS = (
    ("Erdgeschoss", r"\b(?:eg|erdgeschoss)\b"),
    ("Obergeschoss", r"\b(?:og|obergeschoss)\b"),
    ("Dachgeschoss", r"\b(?:dg|dachgeschoss)\b"),
    ("Untergeschoss", r"\b(?:ug|untergeschoss|kellergeschoss)\b"),
)
AREA_RE = re.compile(r"(?P<area>\d{1,4}(?:[.,]\d{1,2})?)\s*(?:m\s*(?:\u00b2|2)|qm)(?![A-Za-z0-9])", re.I)
ROOM_PREFIX_RE = re.compile(r"^(?:raum(?:fl\u00e4che)?|fl\u00e4che|nf|nr\.?|raum-nr\.?)\s*[:#-]?\s*", re.I)
ROOM_TYPE_RE = re.compile(
    r"\b(?:bad|badezimmer|du|wc|k\u00fcche|kind|kinderzimmer|wohnen|essen|schlafen|"
    r"schlafzimmer|diele|flur|hwr|abstell(?:raum)?|b\u00fcro|gast|g\u00e4ste|eltern|"
    r"arbeiten|gruppen[- ]?arbeitsraum|arbeitsraum|ankleide|technik|hobby|garage|treppenhaus|windfang|zimmer|uv)\b",
    re.I,
)
ROOM_START_WORDS = {"wc", "vorraum", "kursraum", "unterrichtsraum", "atrium", "clustermitte", "flur", "treppenraum", "pausen"}
ROOM_TYPE_START_WORDS = ROOM_START_WORDS - {"pausen"}
ROOM_NOTE_RE = re.compile(
    r"raumgrenze|deckenauslass|fenster|ma\u00dfstab|bestand|bauseitig|strangentl|"
    r"geschirrsp\u00fcler|netzwerkkabel|bohrung|siphon|router|lochmass|lochma\u00df|"
    r"\b(?:eg|og|dg|ug|brh|hrb|garderobenhaken)\b|okffb|uk=|^(?:ist|soll|u)(?:\s*:|\s*$)",
    re.I,
)


def detect_floor(*texts: str) -> str:
    sources = [str(text).replace("_", " ").replace("-", " ").lower() for text in texts]

    # Plan names often encode numbered floors as OG1/OG2/OG3, while title blocks
    # may use either "1. Obergeschoss" or "Obergeschoss 1". Check each source
    # for these more specific labels before falling back to an unnumbered floor.
    for searchable in sources:
        numbered_upper_floor = re.search(
            r"\b([1-9])\s*\.?\s*(?:og|obergeschoss)\b|\b(?:og|obergeschoss)\s*([1-9])\b",
            searchable,
        )
        if numbered_upper_floor:
            number = numbered_upper_floor.group(1) or numbered_upper_floor.group(2)
            return f"{number}. Obergeschoss"

    # Sources are supplied with the filename first, so an explicit floor in
    # the filename wins over generic references elsewhere in the drawing.
    for searchable in sources:
        matches = []
        for label, pattern in FLOOR_PATTERNS:
            match = re.search(pattern, searchable)
            if match:
                matches.append((match.start(), label))
        if matches:
            return min(matches)[1]
    return "Geschoss unklar"


def _number(value: str) -> float | None:
    try:
        if "," in value:
            return float(value.replace(".", "").replace(",", "."))
        parts = value.split(".")
        if len(parts) == 2 and len(parts[1]) <= 2:
            return float(value)
        return float(value.replace(".", ""))
    except ValueError:
        return None


def _text_groups(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group nearby PDF words into short, positioned text fragments."""
    lines: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda item: (float(item["top"]), float(item["x0"]))):
        line = next(
            (candidate for candidate in reversed(lines) if abs(float(candidate[0]["top"]) - float(word["top"])) <= 3.5),
            None,
        )
        if line is None:
            lines.append([word])
        else:
            line.append(word)

    groups: list[dict[str, Any]] = []
    for line in lines:
        fragments: list[list[dict[str, Any]]] = []
        for word in sorted(line, key=lambda item: float(item["x0"])):
            starts_measure = re.match(r"(?i)^(?:ist|soll|u)\s*:?$", str(word["text"]))
            word_label = re.sub(r"[^\w-]", "", str(word["text"])).casefold()
            previous_words = {
                re.sub(r"[^\w-]", "", str(part["text"])).casefold()
                for part in (fragments[-1] if fragments else [])
            }
            repeated_room_start = word_label in ROOM_START_WORDS and word_label in previous_words
            starts_adjacent_room = word_label in ROOM_START_WORDS and bool(previous_words & ROOM_TYPE_START_WORDS)
            if (
                not fragments
                or starts_measure
                or repeated_room_start
                or starts_adjacent_room
                or float(word["x0"]) - float(fragments[-1][-1]["x1"]) > 32
            ):
                fragments.append([word])
            else:
                fragments[-1].append(word)
        for fragment in fragments:
            groups.append(
                {
                    "text": " ".join(str(word["text"]) for word in fragment),
                    "x0": min(float(word["x0"]) for word in fragment),
                    "x1": max(float(word["x1"]) for word in fragment),
                    "top": min(float(word["top"]) for word in fragment),
                    "bottom": max(float(word["bottom"]) for word in fragment),
                }
            )
    return groups


def _clean_room_label(text: str) -> str:
    text = AREA_RE.sub("", text)
    text = ROOM_PREFIX_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" :-|\t")
    if re.fullmatch(r"[a-z0-9 ,.:;-]{2,}[A-Z]", text):
        text = text[::-1]
    text = re.sub(r"\bW\s+C\b", "WC", text, flags=re.I)
    text = re.sub(r"\bU\s+V\b", "UV", text, flags=re.I)
    if text.casefold().startswith("m ") and ROOM_TYPE_RE.search(text[2:]):
        text = text[2:].strip()
    if text.endswith(" m") and ROOM_TYPE_RE.search(text[:-2]):
        text = text[:-2].strip()
    return text[:80].strip()


def _looks_like_room_label(text: str) -> bool:
    label = _clean_room_label(text)
    if not label or len(label) > 50 or ROOM_NOTE_RE.search(label):
        return False
    compact = re.sub(r"\s+", "", label).casefold()
    if (
        # Match measurement prefixes only as complete labels. The previous
        # optional-colon expression also matched every room name beginning
        # with "U", including the common label "Unterrichtsraum".
        re.match(r"^(?:ist|soll|u)(?::|\d|$)", compact)
        or compact[::-1].startswith(("ist:", "soll:", "u:"))
        or re.fullmatch(r"[m\u00b2\ufffd]+", compact)
    ):
        return False
    letters = [char for char in label if char.isalpha()]
    if len(letters) < 3 and not ROOM_TYPE_RE.search(label):
        return False
    # Room tags are often uppercase, while room schedules commonly use normal
    # title case (for example "Lager HM" or "Kursraum klein"). Position limits
    # and measurement-label filtering keep nearby annotations out of the match.
    if all(char.isupper() for char in letters) or ROOM_TYPE_RE.search(label):
        return True
    words = re.findall(r"[\w\u00c0-\u024f]+", label, flags=re.UNICODE)
    if words and all(len(word) == 1 for word in words):
        return False
    return 1 <= len(words) <= 5 and len(letters) <= 45


def _associate_room_names(page: Any, page_text: str) -> list[dict[str, Any]]:
    """Return each area with the closest plausible room label by page position."""
    words = page.extract_words(x_tolerance=2, y_tolerance=3, keep_blank_chars=False)
    groups = _text_groups(words)
    expected_areas: Counter[float] = Counter()
    for text_match in AREA_RE.finditer(page_text):
        value = _number(text_match.group("area"))
        if value is not None and 0 < value <= 5000:
            expected_areas[round(value, 2)] += 1
    areas: list[dict[str, Any]] = []
    labels: list[dict[str, Any]] = []
    for group in groups:
        # Some CAD exports split every glyph into a separate PDF word.
        area_text = re.sub(r"\s+", "", group["text"])
        match = AREA_RE.search(area_text)
        if match:
            area = _number(match.group("area"))
            area_key = round(area, 2) if area is not None else None
            accepted_area = False
            if area is not None and 0 < area <= 5000 and expected_areas[area_key] > 0:
                areas.append({**group, "area": area})
                expected_areas[area_key] -= 1
                accepted_area = True
            # Some drawings place the name and area on the same baseline.
            name = _clean_room_label(AREA_RE.sub("", group["text"]))
            if accepted_area and _looks_like_room_label(name):
                labels.append({**group, "text": name})
        else:
            name = _clean_room_label(group["text"])
            if _looks_like_room_label(name):
                labels.append({**group, "text": name})

    # Keep every area found in the page text, even when this PDF's word layer
    # does not expose a usable position for the value.
    for area, count in expected_areas.items():
        areas.extend(
            {"text": "", "x0": 0.0, "x1": 0.0, "top": 0.0, "bottom": 0.0, "area": area, "unpositioned": True}
            for _ in range(count)
        )

    pairs: list[tuple[float, int, int]] = []
    for area_index, area in enumerate(areas):
        if area.get("unpositioned"):
            continue
        area_x = (area["x0"] + area["x1"]) / 2
        area_y = (area["top"] + area["bottom"]) / 2
        for label_index, label in enumerate(labels):
            label_x = (label["x0"] + label["x1"]) / 2
            label_y = (label["top"] + label["bottom"]) / 2
            dx, dy = abs(area_x - label_x), abs(area_y - label_y)
            if dx <= 300 and dy <= 120:
                pairs.append((dy + dx * 0.2, area_index, label_index))

    assigned_areas: dict[int, int] = {}
    assigned_scores: dict[int, float] = {}
    assigned_labels: set[int] = set()
    for score, area_index, label_index in sorted(pairs):
        if area_index not in assigned_areas and label_index not in assigned_labels:
            assigned_areas[area_index] = label_index
            assigned_scores[area_index] = score
            assigned_labels.add(label_index)

    results: list[dict[str, Any]] = []
    for index, area in enumerate(areas):
        label_index = assigned_areas.get(index)
        label = labels[label_index] if label_index is not None else None
        results.append(
            {
                "area": area["area"],
                "name": label["text"] if label else "Raum pr\u00fcfen",
                "area_bbox": (
                    (area["x0"], area["top"], area["x1"], area["bottom"])
                    if not area.get("unpositioned")
                    else None
                ),
                "label_bbox": (
                    (label["x0"], label["top"], label["x1"], label["bottom"])
                    if label
                    else None
                ),
                "match_score": assigned_scores.get(index),
            }
        )
    return results


def render_debug_page(
    pdf_bytes: bytes,
    page_number: int,
    annotations: list[dict[str, Any]],
    resolution: int = 100,
) -> Any:
    """Render an uploaded page with the parser's area/name matches outlined."""
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        if page_number < 1 or page_number > len(pdf.pages):
            raise ValueError(f"PDF-Seite {page_number} ist nicht vorhanden.")
        image = pdf.pages[page_number - 1].to_image(resolution=resolution)
        for annotation in annotations:
            area_bbox = annotation.get("area_bbox")
            label_bbox = annotation.get("label_bbox")
            if area_bbox:
                image.draw_rect(
                    area_bbox,
                    stroke="#25B8C5" if label_bbox else "#E5482D",
                    fill=None,
                    stroke_width=2,
                )
            if label_bbox:
                image.draw_rect(label_bbox, stroke="#37A56B", fill=None, stroke_width=2)
        return image.annotated


def read_uploaded_pdf(filename: str, pdf_bytes: bytes) -> dict[str, Any]:
    """Extract room/area candidates from searchable PDF text and positions.

    This is a review-first parser: it does not claim to understand geometry,
    room boundaries, scale, or scanned drawings.
    """
    rows: list[dict[str, Any]] = []
    messages: list[str] = []
    debug_pages: list[dict[str, Any]] = []
    try:
        with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
            pages = list(pdf.pages)
            if not pages:
                return {"rows": [], "messages": [f"{filename}: PDF enth\u00e4lt keine Seiten."], "pages": 0, "debug_pages": []}

            for page_number, page in enumerate(pages, start=1):
                text = page.extract_text() or ""
                floor = detect_floor(filename, text)
                found_on_page = 0
                page_annotations = _associate_room_names(page, text)
                for match in page_annotations:
                    area, name = match["area"], match["name"]
                    rows.append(
                        {
                            "Geschoss": floor,
                            "Raum-ID": "",
                            "Raumbezeichnung": name,
                            "Raumnummer": "",
                            "Fl\u00e4che (m\u00b2)": area,
                            "Heizstatus": "Pr\u00fcfen",
                            "Datei": Path(filename).name,
                            "PDF-Seite": page_number,
                            "Pr\u00fcfhinweis": (
                                "Kein sicherer Raumname zugeordnet; bitte am Plan pr\u00fcfen."
                                if name == "Raum pr\u00fcfen"
                                else "Raumbezeichnung anhand der Textposition zugeordnet; bitte am Plan abgleichen."
                            ),
                        }
                    )
                    found_on_page += 1
                debug_pages.append(
                    {
                        "Datei": Path(filename).name,
                        "PDF-Seite": page_number,
                        "Geschoss": floor,
                        "annotations": page_annotations,
                    }
                )
                if not text.strip():
                    messages.append(f"{filename}, Seite {page_number}: kein durchsuchbarer Text; vermutlich Scan/OCR erforderlich.")
                elif found_on_page == 0:
                    messages.append(f"{filename}, Seite {page_number}: keine Raumfl\u00e4che mit Einheit m\u00b2 erkannt.")
    except Exception as exc:  # noqa: BLE001 - surfaced as a user-facing import issue
        return {"rows": [], "messages": [f"{filename}: PDF konnte nicht gelesen werden ({exc})."], "pages": 0, "debug_pages": []}

    if not rows and not messages:
        messages.append(f"{filename}: keine Raum-/Fl\u00e4chenkandidaten gefunden.")
    return {"rows": rows, "messages": messages, "pages": len(pages), "debug_pages": debug_pages}
