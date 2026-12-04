"""Deterministic EPUB parser for Sutton Textbook of Radiology & Imaging (8th Ed, Vol 1 & Vol 2)."""

from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from PIL import Image

NCX_NS = {"n": "http://www.daisy.org/z3986/2005/ncx/"}
OPF_NS = {"o": "http://www.idpf.org/2007/opf"}

# Exam triage tiers grounded in FCPS Part 2 Diagnostic Radiology (CPSP Pakistan) blueprint
TIER_1_CHAPTERS = (
    set(range(1, 6))       # Physics & Safety (Ch 1-5)
    | {10}                 # Oncoimaging response & RADS criteria
    | {11, 12, 13, 15, 16, 17, 18, 19}  # Respiratory core (Ch 14 is Tier 2)
    | {21, 22, 24, 25}     # Cardiovascular high-yield
    | set(range(27, 34))   # Conventional AXR, GI, Liver
    | {35, 36, 37}         # Biliary, Pancreas, Peritoneum
    | set(range(38, 44))   # Genitourinary
    | set(range(44, 50))   # GYN + OB Trimesters 1-3
    | {51}                 # Breast
    | {52, 53, 54, 55, 58, 59, 60, 62, 63}  # MSK core
    | {66, 67, 68, 69, 70, 71, 72, 73}      # Head & Neck core
    | set(range(75, 80))   # CNS & Spine
    | {80, 82, 83, 84, 85, 86}  # Pediatrics core
    | {87, 88, 89, 90}     # Trauma & Acute Neuro
    | {93, 94, 95}         # Core IR indications/complications
    | {98, 99}             # Nuclear Medicine & PET-CT
)
TIER_3_CHAPTERS = {6, 7, 8, 9, 74, 91, 92}

VOL2_SECTIONS = [
    (52, 64, "Section G", "Musculoskeletal System and Soft Tissues"),
    (65, 74, "Section H", "Head, Neck, and Dentomaxillofacial Radiology"),
    (75, 79, "Section I", "Central Nervous System and Spine"),
    (80, 86, "Section J", "Pediatric Radiology"),
    (87, 92, "Section K", "Emergency and Trauma Radiology"),
    (93, 97, "Section L", "Interventional Radiology"),
    (98, 99, "Section M", "Nuclear Medicine and Hybrid Imaging"),
]

BOX_RE = re.compile(r"^(Box\s+\d+\.\d+)\b[:\s-]*(.*)$", re.I)
FIG_CAP_RE = re.compile(r"^(Figure|Flowchart)\s+(\d+\.\d+)\b[:\s-]*(.*)$", re.I)
REF_HEADING_RE = re.compile(r"^(Suggested Readings?|References)$", re.I)
TEACHING_RE = re.compile(r"^(Teaching Points?|Take[- ]?Home Points?|Practical Tips|Key Points?|Overall Approach|Summary)\b", re.I)
MODALITY_RULES = [
    ("Flowchart", re.compile(r"\bflowchart\b", re.I)),
    ("PET/Nuclear", re.compile(r"\b(PET|FDG|SPECT|scintigraphy|Tc-99m|MIBG|DMSA|MAG3|DTPA|HIDA|bone scan|V/Q|radionuclide)\b", re.I)),
    ("Mammography", re.compile(r"\b(mammogra|CC view|MLO view|tomosynthesis|DBT|BI-RADS)\b", re.I)),
    ("Fluoroscopy", re.compile(r"\b(barium|swallow|enema|IVU|intravenous uro|MCUG|RGU|HSG|hysterosalpingo|fluoroscop|cholangiogram|ERCP|PTBD|fistulogram)\b", re.I)),
    ("Angiography/IR", re.compile(r"\b(DSA|angiogra|embolization|stent|catheter|transarterial|TACE|TIPS|venogram|nephrostomy)\b", re.I)),
    ("MRI", re.compile(r"\b(MRI|MR\b|T1W|T2W|FLAIR|DWI|ADC|SWI|MRCP|MRA|STIR|gadolinium|chemical shift|PI-RADS)\b", re.I)),
    ("CT", re.compile(r"\b(CT\b|CECT|NCCT|HRCT|CTA|CTU|MDCT|DECT|Hounsfield|HU\b)\b", re.I)),
    ("Ultrasound", re.compile(r"\b(USG|ultrasound|sonogra|Doppler|echocardiogra|TVS|TAS|elastography)\b", re.I)),
    ("Radiograph", re.compile(r"\b(radiograph|chest X-?ray|CXR|plain film|KUB|AP view|lateral view|PA view|OPG|orthopantomogram)\b", re.I)),
]


def _local(tag: str) -> str:
    return tag.split("}")[-1].lower() if isinstance(tag, str) else ""


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _elem_text(el: ET.Element) -> str:
    """Extract readable text while inserting whitespace across block boundaries inside cells/headings."""
    parts: list[str] = []
    block_tags = {"p", "div", "li", "br", "tr"}

    def walk(node: ET.Element) -> None:
        tag = _local(node.tag)
        if tag in block_tags and parts:
            parts.append(" ")
        if node.text:
            parts.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if tag in block_tags:
            parts.append(" ")

    walk(el)
    return _clean_text("".join(parts))


def _chapter_tier(ch_num: int | None) -> int:
    if ch_num is None:
        return 1  # Centres of Ossification Appendix
    if ch_num in TIER_1_CHAPTERS:
        return 1
    if ch_num in TIER_3_CHAPTERS:
        return 3
    return 2


def _infer_modalities(text: str) -> list[str]:
    found = [name for name, pat in MODALITY_RULES if pat.search(text)]
    return found or ["Diagram/Other"]


def _split_heading_num(title: str) -> tuple[int | None, str]:
    m = re.match(r"^(?:Chapter\s+)?(\d+)[:\s]+(.+)$", title.strip(), re.I)
    if m:
        return int(m.group(1)), m.group(2).strip()
    return None, title.strip()


def _vol2_section(ch_num: int | None) -> tuple[str, str]:
    if ch_num is None:
        return "Appendix", "Centres of Ossification"
    for lo, hi, sec_id, sec_title in VOL2_SECTIONS:
        if lo <= ch_num <= hi:
            return sec_id, sec_title
    return "Section ?", "Other"


def expand_html_table(table_el: ET.Element, table_id: str, anchor_id: str = "") -> dict[str, Any]:
    """Expand an HTML <table> into a colspan/rowspan-safe 2D matrix preserving cell images."""
    caption = ""
    raw_rows: list[tuple[bool, list[ET.Element]]] = []

    for child in table_el:
        ctag = _local(child.tag)
        if ctag == "caption":
            caption = _elem_text(child)
        elif ctag in ("thead", "tbody", "tfoot"):
            is_head = ctag == "thead"
            for tr in child:
                if _local(tr.tag) == "tr":
                    cells = [c for c in tr if _local(c.tag) in ("th", "td")]
                    if cells:
                        raw_rows.append((is_head, cells))
        elif ctag == "tr":
            cells = [c for c in child if _local(c.tag) in ("th", "td")]
            if cells:
                raw_rows.append((False, cells))

    # Build expanded matrix resolving colspan and rowspan
    grid: list[list[dict[str, Any] | None]] = []
    row_is_header: list[bool] = []

    for r_idx, (in_thead, cells) in enumerate(raw_rows):
        while len(grid) <= r_idx:
            grid.append([])
        has_th = in_thead or all(_local(c.tag) == "th" for c in cells)
        row_is_header.append(has_th)
        c_idx = 0
        for cell in cells:
            while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                c_idx += 1
            try:
                colspan = max(1, int(cell.attrib.get("colspan", "1")))
            except ValueError:
                colspan = 1
            try:
                rowspan = max(1, int(cell.attrib.get("rowspan", "1")))
            except ValueError:
                rowspan = 1

            text = _elem_text(cell)
            imgs = [im.attrib.get("src", "") for im in cell.iter() if _local(im.tag) == "img" and im.attrib.get("src")]
            payload = {"text": text, "images": imgs}

            for dr in range(rowspan):
                rr = r_idx + dr
                while len(grid) <= rr:
                    grid.append([])
                while len(grid[rr]) < c_idx + colspan:
                    grid[rr].append(None)
                for dc in range(colspan):
                    # Repeat spanned text cleanly so column queries stay aligned
                    grid[rr][c_idx + dc] = dict(payload)
            c_idx += colspan

    max_cols = max((len(r) for r in grid), default=0)
    norm_rows = []
    for r in grid:
        padded = [cell if cell is not None else {"text": "", "images": []} for cell in r]
        while len(padded) < max_cols:
            padded.append({"text": "", "images": []})
        norm_rows.append(padded)

    # First row is header if explicit <thead>/<th> or if table has >=2 rows
    header_rows: list[list[dict[str, Any]]] = []
    body_rows: list[list[dict[str, Any]]] = []
    for idx, r in enumerate(norm_rows):
        if row_is_header[idx] and not body_rows:
            header_rows.append(r)
        else:
            body_rows.append(r)
    if not header_rows and len(body_rows) >= 2 and not any(c["images"] for c in body_rows[0]):
        header_rows = [body_rows[0]]
        body_rows = body_rows[1:]

    return {
        "table_id": table_id,
        "anchor_id": anchor_id,
        "caption": caption,
        "headers": header_rows,
        "rows": body_rows,
        "col_count": max_cols,
        "row_count": len(body_rows),
        "raw_word_count": sum(len(c["text"].split()) for r in norm_rows for c in r) + len(caption.split()),
    }


def build_css_heading_ranks(z: zipfile.ZipFile) -> dict[str, int]:
    """Infer true heading hierarchy (2..5) from stylesheet font-size and color tokens."""
    ranks: dict[str, int] = {}
    try:
        css = z.read("stylesheet.css").decode("utf-8", errors="replace")
    except KeyError:
        return ranks

    for m in re.finditer(r"\.(heading_[a-zA-Z0-9_-]+)\s*\{([^}]+)\}", css):
        cls, body = m.group(1), m.group(2)
        fs_m = re.search(r"font-size\s*:\s*([0-9.]+)em", body)
        fs = float(fs_m.group(1)) if fs_m else 1.0
        color_m = re.search(r"color\s*:\s*([^;]+)", body)
        color = color_m.group(1).strip().lower() if color_m else ""
        if fs >= 1.55:
            ranks[cls] = 2
        elif fs >= 1.2:
            ranks[cls] = 3
        elif color in ("#747574", "gray", "grey") or fs < 0.95:
            ranks[cls] = 5
        else:
            ranks[cls] = 4
    return ranks


@dataclass
class ChapterSpec:
    volume: int
    chapter_id: str
    chapter_num: int | None
    title: str
    section_id: str
    section_title: str
    tier: int
    files: list[str]
    ref_anchor_ids: set[str] = field(default_factory=set)
    toc_anchor_ids: set[str] = field(default_factory=set)


def discover_chapters(epub_path: Path, volume: int) -> list[ChapterSpec]:
    """Read content.opf and toc.ncx to build ordered chapter specifications."""
    with zipfile.ZipFile(epub_path, "r") as z:
        opf = ET.fromstring(z.read("content.opf"))
        ncx = ET.fromstring(z.read("toc.ncx"))

    id_to_href: dict[str, str] = {}
    for item in opf.findall(".//o:manifest/o:item", OPF_NS):
        id_to_href[item.attrib["id"]] = item.attrib["href"]
    spine: list[str] = []
    for ref in opf.findall(".//o:spine/o:itemref", OPF_NS):
        href = id_to_href.get(ref.attrib["idref"], "")
        if href:
            spine.append(href)

    def files_for(src: str) -> list[str]:
        base_file = src.split("#")[0]
        if "_split_000." in base_file:
            prefix = base_file.replace("_split_000.xhtml", "_split_")
            return [h for h in spine if h.startswith(prefix)]
        return [base_file]

    def collect_ref_ids(np_el: ET.Element) -> set[str]:
        ids: set[str] = set()
        for sub in np_el.findall("n:navPoint", NCX_NS):
            lbl = _clean_text(sub.findtext("n:navLabel/n:text", "", NCX_NS))
            src = sub.find("n:content", NCX_NS).attrib.get("src", "")
            if REF_HEADING_RE.match(lbl) and "#" in src:
                ids.add(src.split("#", 1)[1])
        return ids

    def collect_toc_ids(np_el: ET.Element) -> set[str]:
        ids: set[str] = set()
        for sub in np_el.findall("n:navPoint", NCX_NS):
            lbl = _clean_text(sub.findtext("n:navLabel/n:text", "", NCX_NS))
            src = sub.find("n:content", NCX_NS).attrib.get("src", "")
            if not REF_HEADING_RE.match(lbl) and "#" in src:
                ids.add(src.split("#", 1)[1])
        return ids

    specs: list[ChapterSpec] = []
    nav_map = ncx.find("n:navMap", NCX_NS)
    if nav_map is None:
        return specs

    if volume == 1:
        for sec in nav_map.findall("n:navPoint", NCX_NS):
            slbl = _clean_text(sec.findtext("n:navLabel/n:text", "", NCX_NS))
            if not slbl.startswith("Section "):
                continue
            m_sec = re.match(r"^(Section\s+[A-Z])\s+(.+)$", slbl)
            sec_id = m_sec.group(1) if m_sec else slbl
            sec_title = m_sec.group(2) if m_sec else slbl
            for ch in sec.findall("n:navPoint", NCX_NS):
                clbl = _clean_text(ch.findtext("n:navLabel/n:text", "", NCX_NS))
                csrc = ch.find("n:content", NCX_NS).attrib.get("src", "")
                cnum, ctitle = _split_heading_num(clbl)
                cid = f"V1_Ch{cnum:02d}" if cnum is not None else "V1_App"
                specs.append(
                    ChapterSpec(
                        volume=1,
                        chapter_id=cid,
                        chapter_num=cnum,
                        title=ctitle,
                        section_id=sec_id,
                        section_title=sec_title,
                        tier=_chapter_tier(cnum),
                        files=files_for(csrc),
                        ref_anchor_ids=collect_ref_ids(ch),
                        toc_anchor_ids=collect_toc_ids(ch),
                    )
                )
    else:
        for ch in nav_map.findall("n:navPoint", NCX_NS):
            clbl = _clean_text(ch.findtext("n:navLabel/n:text", "", NCX_NS))
            csrc = ch.find("n:content", NCX_NS).attrib.get("src", "")
            subpoints = ch.findall("n:navPoint", NCX_NS)
            if not subpoints:
                continue
            cnum, ctitle = _split_heading_num(clbl)
            sec_id, sec_title = _vol2_section(cnum)
            # Vol 2 Chapter 99 navPoint contains Appendix "Centres of Ossification" as its last file
            flist = files_for(csrc)
            if cnum == 99:
                # Split out Centres of Ossification into its own clean spec
                oss_src = ""
                for sub in subpoints:
                    slbl = _clean_text(sub.findtext("n:navLabel/n:text", "", NCX_NS))
                    if "ossification" in slbl.lower():
                        oss_src = sub.find("n:content", NCX_NS).attrib.get("src", "").split("#")[0]
                ch99_files = [f for f in flist if f != oss_src]
                specs.append(
                    ChapterSpec(
                        volume=2,
                        chapter_id=f"V2_Ch{cnum:02d}",
                        chapter_num=cnum,
                        title=ctitle,
                        section_id=sec_id,
                        section_title=sec_title,
                        tier=_chapter_tier(cnum),
                        files=ch99_files,
                        ref_anchor_ids=collect_ref_ids(ch),
                        toc_anchor_ids=collect_toc_ids(ch),
                    )
                )
                if oss_src:
                    specs.append(
                        ChapterSpec(
                            volume=2,
                            chapter_id="V2_App_Ossification",
                            chapter_num=None,
                            title="Centres of Ossification",
                            section_id="Appendix",
                            section_title="Centres of Ossification",
                            tier=1,
                            files=[oss_src],
                            ref_anchor_ids=set(),
                        )
                    )
                continue

            specs.append(
                ChapterSpec(
                    volume=2,
                    chapter_id=f"V2_Ch{cnum:02d}" if cnum is not None else "V2_App",
                    chapter_num=cnum,
                    title=ctitle,
                    section_id=sec_id,
                    section_title=sec_title,
                    tier=_chapter_tier(cnum),
                    files=flist,
                    ref_anchor_ids=collect_ref_ids(ch),
                    toc_anchor_ids=collect_toc_ids(ch),
                )
            )
    return specs


def _resolve_img_zip_path(xhtml_path: str, src: str) -> str:
    if "/" in xhtml_path:
        base = xhtml_path.rsplit("/", 1)[0]
        cand = f"{base}/{src}".replace("/./", "/")
    else:
        cand = src
    return cand


def _export_webp(
    z: zipfile.ZipFile,
    zip_img_path: str,
    media_root: Path,
    vol: int,
    exported_cache: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if zip_img_path in exported_cache:
        return exported_cache[zip_img_path]
    try:
        raw = z.read(zip_img_path)
    except KeyError:
        return None

    sha = hashlib.sha256(raw).hexdigest()[:16]
    stem = Path(zip_img_path).stem
    rel_path = Path(f"vol{vol}") / f"{stem}_{sha}.webp"
    out_path = media_root / rel_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(io.BytesIO(raw)) as im:
        w, h = im.size
        if w < 16 or h < 16:
            return None
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        if not out_path.exists():
            im.save(out_path, format="WEBP", quality=88, method=4)

    info = {
        "zip_path": zip_img_path,
        "media_rel": rel_path.as_posix(),
        "width": w,
        "height": h,
        "orig_bytes": len(raw),
        "webp_bytes": out_path.stat().st_size,
        "sha256_16": sha,
    }
    exported_cache[zip_img_path] = info
    return info


def _heading_level(el: ET.Element, css_ranks: dict[str, int], toc_ids: set[str]) -> int | None:
    tag = _local(el.tag)
    cls = el.attrib.get("class", "")
    is_h = tag in ("h1", "h2", "h3", "h4", "h5", "h6")
    is_div_h = "heading_" in cls and tag in ("div", "p")
    if not (is_h or is_div_h):
        return None
    if el.attrib.get("id", "") in toc_ids:
        return 2
    for c in cls.split():
        if c in css_ranks:
            return css_ranks[c]
    if is_h:
        return int(tag[1])
    return 2


def _extract_links(el: ET.Element, current_file: str) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    for a in el.iter():
        if _local(a.tag) == "a":
            href = a.attrib.get("href", "")
            txt = _elem_text(a)
            if href and "#" in href and not re.match(r"^\[\d+(?:[,–-]\d+)*\]$", txt):
                tgt_file, tgt_id = href.split("#", 1)
                if not tgt_file:
                    tgt_file = Path(current_file).name
                links.append({"text": txt, "target_file": tgt_file, "target_id": tgt_id})
    return links


def parse_chapter(
    z: zipfile.ZipFile,
    spec: ChapterSpec,
    media_root: Path | None = None,
    exported_cache: dict[str, dict[str, Any]] | None = None,
    css_ranks: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Deterministically extract structured chunks, tables, figures, boxes, and cross-links for one chapter."""
    if exported_cache is None:
        exported_cache = {}
    if css_ranks is None:
        css_ranks = build_css_heading_ranks(z)

    chunks: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    figures: list[dict[str, Any]] = []
    boxes: list[dict[str, Any]] = []
    cross_links: list[dict[str, Any]] = []

    heading_stack: list[tuple[int, str]] = [(1, spec.title)]
    cur_paragraphs: list[dict[str, Any]] = []
    cur_words = 0
    chunk_seq = 0
    tbl_seq = 0
    fig_seq = 0
    box_seq = 0
    in_references = False
    ref_words = 0

    pending_imgs: list[dict[str, Any]] = []
    active_box: dict[str, Any] | None = None
    in_box_div = False

    def current_heading_path() -> list[str]:
        return [t for _, t in heading_stack]

    def flush_chunk() -> None:
        nonlocal cur_paragraphs, cur_words, chunk_seq
        if not cur_paragraphs:
            return
        chunk_seq += 1
        cid = f"{spec.chapter_id}_C{chunk_seq:04d}"
        chunks.append(
            {
                "chunk_id": cid,
                "chapter_id": spec.chapter_id,
                "heading_path": current_heading_path(),
                "word_count": cur_words,
                "paragraphs": cur_paragraphs,
            }
        )
        cur_paragraphs = []
        cur_words = 0

    def flush_box() -> None:
        nonlocal active_box, in_box_div
        if active_box is not None:
            boxes.append(active_box)
            active_box = None
        in_box_div = False

    def _is_box_outer_div(el: ET.Element) -> bool:
        """Detect outer <div id='...'> wrappers whose first header child contains 'Box X.Y'."""
        if _local(el.tag) != "div" or not el.attrib.get("id"):
            return False
        children = list(el)
        if not children:
            return False
        first_txt = _elem_text(children[0])
        return bool(BOX_RE.match(first_txt)) and len(first_txt.split()) <= 12

    def add_paragraph(text: str, is_bullet: bool, p_id: str, links: list[dict[str, str]]) -> None:
        nonlocal cur_words
        if not text:
            return
        w = len(text.split())
        if cur_words >= 900 and cur_paragraphs:
            flush_chunk()
        cur_paragraphs.append(
            {
                "id": p_id,
                "text": text,
                "is_bullet": is_bullet,
                "is_teaching_point": bool(TEACHING_RE.match(text)),
                "links": links,
            }
        )
        cur_words += w
        for lk in links:
            cross_links.append(
                {
                    "source_chapter": spec.chapter_id,
                    "source_chunk_hint": f"{spec.chapter_id}_C{chunk_seq + 1:04d}",
                    "text": lk["text"],
                    "target_file": lk["target_file"],
                    "target_id": lk["target_id"],
                }
            )

    def bind_figure_caption(cap_text: str, cap_id: str, anchor_id: str) -> None:
        nonlocal fig_seq, pending_imgs
        if not pending_imgs:
            return
        fig_seq += 1
        m = FIG_CAP_RE.match(cap_text)
        kind = m.group(1).title() if m else "Figure"
        label = f"{kind} {m.group(2)}" if m else f"Figure {spec.chapter_num or 'App'}.{fig_seq}"
        fid = f"{spec.chapter_id}_F{fig_seq:03d}"
        imgs_out = []
        for im in pending_imgs:
            media_info = None
            if media_root is not None:
                media_info = _export_webp(z, im["zip_path"], media_root, spec.volume, exported_cache)
            imgs_out.append(
                {
                    "zip_path": im["zip_path"],
                    "media_rel": media_info["media_rel"] if media_info else None,
                    "width": media_info["width"] if media_info else None,
                    "height": media_info["height"] if media_info else None,
                }
            )
        figures.append(
            {
                "figure_id": fid,
                "chapter_id": spec.chapter_id,
                "label": label,
                "is_flowchart": kind.lower() == "flowchart",
                "caption": cap_text,
                "anchor_ids": [a for a in dict.fromkeys([anchor_id, cap_id] + [i["anchor_id"] for i in pending_imgs]) if a],
                "heading_path": current_heading_path(),
                "modalities": _infer_modalities(cap_text),
                "images": imgs_out,
            }
        )
        pending_imgs = []

    def walk_body(node: ET.Element, xhtml_path: str, nearest_anchor: str = "") -> None:
        nonlocal in_references, ref_words, tbl_seq, box_seq, active_box, in_box_div, pending_imgs

        node_id = node.attrib.get("id", "") or nearest_anchor
        tag = _local(node.tag)

        # Reference cut-off detection via TOC anchor IDs or reference headings
        if node.attrib.get("id", "") in spec.ref_anchor_ids:
            flush_box()
            flush_chunk()
            in_references = True

        lvl = _heading_level(node, css_ranks, spec.toc_anchor_ids)
        if lvl is not None:
            htext = _elem_text(node)
            if REF_HEADING_RE.match(htext):
                flush_box()
                flush_chunk()
                in_references = True
                return
            if in_references:
                ref_words += len(htext.split())
                return
            if htext:
                flush_box()
                flush_chunk()
                # Skip duplicate chapter title heading on first entry
                if not (len(heading_stack) == 1 and htext.lower() == spec.title.lower()):
                    while heading_stack and heading_stack[-1][0] >= lvl:
                        heading_stack.pop()
                    heading_stack.append((lvl, htext))
            return

        if in_references:
            if tag in ("p", "li", "div") and not any(_local(c.tag) in ("p", "div", "table") for c in node):
                ref_words += len(_elem_text(node).split())
            else:
                for child in node:
                    walk_body(child, xhtml_path, node_id)
            return

        # Tables (including tables inside Boxes)
        if tag == "table":
            tbl_seq += 1
            tid = f"{spec.chapter_id}_T{tbl_seq:03d}"
            tdata = expand_html_table(node, tid, node_id)
            for row in tdata["headers"] + tdata["rows"]:
                for cell in row:
                    if cell["images"] and media_root is not None:
                        rels = []
                        for src in cell["images"]:
                            zp = _resolve_img_zip_path(xhtml_path, src)
                            mi = _export_webp(z, zp, media_root, spec.volume, exported_cache)
                            if mi:
                                rels.append(mi["media_rel"])
                        cell["media_rels"] = rels
            if not tdata["caption"] and cur_paragraphs:
                last_p = cur_paragraphs[-1]["text"]
                if re.match(r"^Table\s+\d+\.\d+", last_p, re.I):
                    tdata["caption"] = last_p
            tdata["chapter_id"] = spec.chapter_id
            tdata["heading_path"] = current_heading_path()
            tables.append(tdata)
            if active_box is not None:
                active_box["table_ids"].append(tid)
            return

        # Images (outside tables — tables return early above)
        if tag == "img":
            src = node.attrib.get("src", "")
            if src:
                pending_imgs.append(
                    {
                        "zip_path": _resolve_img_zip_path(xhtml_path, src),
                        "anchor_id": node_id,
                    }
                )
            return

        # Paragraphs
        if tag == "p":
            txt = _elem_text(node)
            if not txt:
                return
            bm = BOX_RE.match(txt)
            if bm and len(txt.split()) <= 12:
                # Only open a new Box if not already opened by its outer div wrapper
                if active_box is None or active_box["label"].lower() != bm.group(1).lower():
                    flush_box()
                    box_seq += 1
                    active_box = {
                        "box_id": f"{spec.chapter_id}_B{box_seq:03d}",
                        "chapter_id": spec.chapter_id,
                        "label": bm.group(1),
                        "title": bm.group(2).strip(),
                        "anchor_id": node_id,
                        "heading_path": current_heading_path(),
                        "items": [],
                        "table_ids": [],
                    }
                return

            if pending_imgs and FIG_CAP_RE.match(txt):
                bind_figure_caption(txt, node.attrib.get("id", ""), node_id)
                return

            if active_box is not None:
                p_cls = node.attrib.get("class", "")
                if in_box_div:
                    if not active_box["title"]:
                        active_box["title"] = txt
                    else:
                        active_box["items"].append(txt)
                    return
                # Sibling box fallback (e.g. Box 35.13 whose header div closed early)
                if p_cls in ("class_sf", "class_svx", "class_sv2") or txt[0] in ("■", "◾", "•", "◦", "▪"):
                    if not active_box["title"] and p_cls in ("class_sf", "class_svx"):
                        active_box["title"] = txt
                    else:
                        active_box["items"].append(txt)
                    return
                flush_box()

            links = _extract_links(node, xhtml_path)
            is_bullet = txt[0] in ("■", "◾", "•", "◦", "▪", "➢", "➔")
            add_paragraph(txt, is_bullet, node.attrib.get("id", ""), links)
            return

        # Detect outer Box wrapper divs cleanly across all chapter styles
        opened_box_here = False
        if active_box is None and _is_box_outer_div(node):
            first_txt = _elem_text(list(node)[0])
            bm = BOX_RE.match(first_txt)
            if bm:
                box_seq += 1
                active_box = {
                    "box_id": f"{spec.chapter_id}_B{box_seq:03d}",
                    "chapter_id": spec.chapter_id,
                    "label": bm.group(1),
                    "title": bm.group(2).strip(),
                    "anchor_id": node.attrib.get("id", "") or node_id,
                    "heading_path": current_heading_path(),
                    "items": [],
                    "table_ids": [],
                }
                if len(list(node)) > 1:
                    in_box_div = True
                    opened_box_here = True

        for child in node:
            walk_body(child, xhtml_path, node_id)

        if opened_box_here:
            flush_box()

    for xhtml_path in spec.files:
        raw = z.read(xhtml_path).decode("utf-8", errors="replace")
        root = ET.fromstring(raw)
        body = next((el for el in root.iter() if _local(el.tag) == "body"), root)
        walk_body(body, xhtml_path)

    flush_box()
    flush_chunk()

    # Handle any leftover uncaptioned images cleanly as standalone figures (e.g., Centres of Ossification plates)
    if pending_imgs:
        for im in list(pending_imgs):
            fig_seq += 1
            fid = f"{spec.chapter_id}_F{fig_seq:03d}"
            media_info = _export_webp(z, im["zip_path"], media_root, spec.volume, exported_cache) if media_root else None
            if media_info is None and media_root is not None:
                continue
            figures.append(
                {
                    "figure_id": fid,
                    "chapter_id": spec.chapter_id,
                    "label": f"{spec.chapter_id} Plate {fig_seq}",
                    "is_flowchart": False,
                    "caption": spec.title,
                    "anchor_ids": [im["anchor_id"]] if im["anchor_id"] else [],
                    "heading_path": current_heading_path(),
                    "modalities": _infer_modalities(spec.title),
                    "images": [
                        {
                            "zip_path": im["zip_path"],
                            "media_rel": media_info["media_rel"] if media_info else None,
                            "width": media_info["width"] if media_info else None,
                            "height": media_info["height"] if media_info else None,
                        }
                    ],
                }
            )
        pending_imgs = []

    body_words = sum(c["word_count"] for c in chunks)
    table_words = sum(t["raw_word_count"] for t in tables)
    caption_words = sum(len(f["caption"].split()) for f in figures)

    return {
        "chapter_id": spec.chapter_id,
        "volume": spec.volume,
        "chapter_num": spec.chapter_num,
        "title": spec.title,
        "section_id": spec.section_id,
        "section_title": spec.section_title,
        "tier": spec.tier,
        "stats": {
            "chunks": len(chunks),
            "prose_words": body_words,
            "table_count": len(tables),
            "table_words": table_words,
            "figure_count": len(figures),
            "image_file_count": sum(len(f["images"]) for f in figures),
            "flowchart_count": sum(1 for f in figures if f["is_flowchart"]),
            "caption_words": caption_words,
            "box_count": len(boxes),
            "stripped_ref_words": ref_words,
            "cross_link_count": len(cross_links),
        },
        "chunks": chunks,
        "tables": tables,
        "figures": figures,
        "boxes": boxes,
        "cross_links": cross_links,
    }
