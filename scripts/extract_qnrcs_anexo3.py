# -*- coding: utf-8 -*-
"""Extract Anexo III (Medidas de Ciberseguranca Minimas) from QNRCS_CM.pdf.

Column-crop approach (no cross-column bleed):
  * Per page, derive the table's 4 vertical rules (left | split0 | split1 | right)
    from its own ruling edges (they shift a few points page to page).
  * Crop the COL0 strip and read its text lines; lines starting with a control
    code (e.g. GR.CO-3) are the authoritative row anchors with their y position.
  * For each row band [anchor_i, anchor_i+1), crop col1 and col2 strips to that
    band and extract their text -> medida / criterio. Cropping isolates columns,
    so text never bleeds between them.
  * Page-break continuation: the band above the first anchor (col1/col2 only)
    appends to the previous row.

Anexo III spans pages 97..147 (0-indexed). Anexo IV starts at 148.
Outputs scripts/qnrcs_anexo3.json : [{level, page, control_code, control_text, medida, criterio}].
"""
import json
import re
import pdfplumber

PDF = "QNRCS_CM.pdf"
OUT = "scripts/qnrcs_anexo3.json"
PAGES = range(97, 148)

LEVELS = ["Básico", "Substancial", "Elevado"]
CODE_RE = re.compile(r"^([A-Z]{2}\.[A-Z]{2})\s*-?\s*(\d+)")
# Continuation pages start the table near the very top (~73); only section-start
# pages carry a title/header above that. Keep TABLE_TOP low and drop title/header
# text by content (titles/levels are never control codes, so never false anchors).
TABLE_TOP = 55.0
FOOTER_MARGIN = 28.0       # ignore page-number footer band at bottom
BAND_MARGIN = 11.0         # shift row band edges up so neighbour lines don't bleed in
CORRECTIONS = {"tecn ologias": "tecnologias"}  # PDF renderer mid-word gap fixes


def norm_code(s):
    m = CODE_RE.match(s.strip())
    return f"{m.group(1)}-{m.group(2)}" if m else None


def table_x_lines(page):
    """Return [left, split0, split1, right] from clustered vertical rules."""
    xs = sorted(e["x0"] for e in page.vertical_edges)
    clusters = []
    for x in xs:
        # gap > 10: merge double-drawn borders (a single rule appears as ~6px
        # apart twin edges) while keeping real ~160px-wide columns separate.
        if not clusters or x - clusters[-1][-1] > 10:
            clusters.append([x])
        else:
            clusters[-1].append(x)
    c = [sum(g) / len(g) for g in clusters]
    if len(c) >= 4:
        return [c[0], c[1], c[2], c[-1]]
    if len(c) == 3:
        return [c[0], c[1], c[2], 516.0]
    return [74.0, 235.0, 398.0, 514.0]


def page_level(page):
    """Return (level, title_top) if a standalone level header line exists, else (None, None).
    The level title can appear mid-page: the previous level's last control wraps
    above it, the new level's controls start below it."""
    for ln in page.extract_text_lines(strip=True):
        if ln["text"] in LEVELS:
            return ln["text"], ln["top"]
    return None, None


def header_bottom(page):
    """Bottom y of the repeating column-header row (may appear on any page),
    detected by header-only signatures so content lines are never matched."""
    hb = TABLE_TOP
    for ln in page.extract_text_lines(strip=True):
        t = ln["text"]
        if ln["top"] < 170 and (
            "Controlo" in t
            or "Critério de Verificação" in t
            or "Cibersegurança Cibersegurança" in t
        ):
            hb = max(hb, ln["bottom"])
    return hb


def strip_text(page, x0, top, x1, bottom):
    if bottom - top < 2 or x1 - x0 < 2:
        return ""
    crop = page.crop((x0, top, x1, min(bottom, page.height)))
    txt = crop.extract_text(x_tolerance=1.5, y_tolerance=2) or ""
    # drop bare page-number footer lines
    lines = [s for ln in txt.split("\n") if (s := ln.strip()) and not re.fullmatch(r"\d{1,3}", s)]
    out = re.sub(r"\s+", " ", " ".join(lines)).strip()
    # rejoin compound words split at a line-wrap hyphen (e.g. "pós- incidente",
    # "e- mail"); only between lowercase letters, so code suffixes like "5- São"
    # and real dash usage are left intact.
    out = re.sub(r"([a-zà-ÿ])-\s+([a-zà-ÿ])", r"\1-\2", out)
    # mend the lone wide mid-word gap the PDF renderer inserts (verified unique
    # against the pdftotext rendering of the same document).
    for broken, fixed in CORRECTIONS.items():
        out = out.replace(broken, fixed)
    return out


def main():
    rows = []
    current_level = None

    with pdfplumber.open(PDF) as pdf:
        for pno in PAGES:
            page = pdf.pages[pno]
            lvl, lvl_top = page_level(page)
            left, s0, s1, right = table_x_lines(page)
            bottom = page.height - FOOTER_MARGIN

            # Anchors from the isolated col0 strip. On a mid-page level transition
            # only the codes BELOW the level title belong to the new level.
            col0 = page.crop((left, TABLE_TOP, s0, page.height))
            anchors = []
            for ln in col0.extract_text_lines(strip=True):
                code = norm_code(ln["text"])
                if code and ln["top"] < bottom and (lvl is None or ln["top"] > lvl_top):
                    anchors.append((ln["top"], code, ln["text"]))
            anchors.sort(key=lambda t: t[0])
            tops = [a[0] for a in anchors]

            # Page-break continuation: the band above the first new-level anchor
            # belongs to the previous control wrapped from the prior page. On a
            # level-transition page it is the slice above the level title; on a
            # plain continuation page it is below any repeated column header up to
            # the first anchor (or the whole table region if the page has none).
            if lvl is not None:
                cont_top, cont_bottom = TABLE_TOP, lvl_top - BAND_MARGIN
            else:
                # +BAND_MARGIN: a crop's top edge otherwise catches the header
                # line whose baseline sits exactly at header_bottom.
                cont_top = header_bottom(page) + BAND_MARGIN
                cont_bottom = (tops[0] - BAND_MARGIN) if tops else bottom
            if rows and cont_bottom - cont_top > 4:
                med = strip_text(page, s0, cont_top, s1, cont_bottom)
                cri = strip_text(page, s1, cont_top, right, cont_bottom)
                if med:
                    rows[-1]["medida"] = (rows[-1]["medida"] + " " + med).strip()
                if cri:
                    rows[-1]["criterio"] = (rows[-1]["criterio"] + " " + cri).strip()

            if lvl is not None:
                current_level = lvl

            for i, (atop, code, ctext) in enumerate(anchors):
                nxt = (tops[i + 1] if i + 1 < len(tops) else bottom + BAND_MARGIN)
                top = atop - BAND_MARGIN
                bot = nxt - BAND_MARGIN
                rows.append({
                    "level": current_level,
                    "page": pno,
                    "control_code": code,
                    "control_text": strip_text(page, left, top, s0, bot),
                    "medida": strip_text(page, s0, top, s1, bot),
                    "criterio": strip_text(page, s1, top, right, bot),
                })

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    _report(rows)


def _report(rows):
    from collections import Counter
    print("total rows:", len(rows))
    print("by level:", dict(Counter(r["level"] for r in rows)))
    print("empty:", [(r["level"], r["control_code"]) for r in rows if not r["medida"] or not r["criterio"]])
    print("level None:", sum(1 for r in rows if r["level"] is None))
    for lv in LEVELS:
        codes = [r["control_code"] for r in rows if r["level"] == lv]
        dups = sorted(c for c in set(codes) if codes.count(c) > 1)
        print(f"{lv}: {len(codes)} rows, dups={dups}")
    # bleed check: does a row's medida end with the start of the next row's medida?
    bleed = []
    for a, b in zip(rows, rows[1:]):
        for key in ("medida", "criterio"):
            head = " ".join(b[key].split()[:3])
            if head and a[key].endswith(head):
                bleed.append((a["level"], a["control_code"], key))
    print("bleed suspects:", bleed)
    # truncation check: medida/criterio that end without sentence punctuation
    trunc = [(r["level"], r["control_code"], k) for r in rows for k in ("medida", "criterio")
             if r[k] and r[k][-1] not in ".:)]"]
    print("no-end-punct (possible truncation):", len(trunc), trunc[:12])


if __name__ == "__main__":
    main()
