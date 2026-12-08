"""Priority 4: Team outputs — Excel (.xlsx), Gioia Figure (.svg/.png), and REFI-QDA (.qdpx for MAXQDA)."""

from __future__ import annotations

import html
import io
import textwrap
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .labels import parse_level_names
from .report import _leaves
from .util import QlsError, now


def _level_titles(rep: dict, paper_terms: bool = False, level_names: str | dict | None = None) -> list[str]:
    levels = rep["levels"]
    lbls = parse_level_names(level_names, levels, paper_terms=paper_terms)
    return [lbls.get(lv, (lv, lv + "s"))[0].title() for lv in levels]


def to_excel(rep: dict, out_path: str | Path, paper_terms: bool = False,
             level_names: str | dict | None = None) -> Path:
    """Export the run in paper Appendix B.5 Excel format (.xlsx)."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as exc:
        raise QlsError("openpyxl is required for Excel export: pip install openpyxl") from exc

    wb = Workbook()
    titles = _level_titles(rep, paper_terms=paper_terms, level_names=level_names)
    levels = rep["levels"]
    hdr_font = Font(bold=True, color="FFFFFF")
    hdr_fill = PatternFill("solid", fgColor="1E293B")
    wrap = Alignment(vertical="top", wrap_text=True)

    def style_header(ws, cols: list[str]) -> None:
        ws.append(cols)
        ws.freeze_panes = "A2"
        for cell in ws[1]:
            cell.font = hdr_font
            cell.fill = hdr_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)

    # Sheet 1: Data Structure (Appendix B.5 style: Theme -> Category -> Code -> Quote -> Source -> Type -> Reason)
    ws = wb.active
    ws.title = "Data Structure"
    rev_titles = list(reversed(titles))
    style_header(ws, rev_titles + ["Quote ID", "Quote Text", "Source", "Source Type", "Reason", f"{titles[0]} Description"])

    def walk(node: dict, path_labels: list[str]) -> None:
        me = f"{node['id']} {node['label']}"
        if "quotes" in node:
            padded = path_labels + [""] * max(0, len(levels) - 1 - len(path_labels)) + [me]
            for q in node["quotes"]:
                ws.append(padded + [
                    q.get("quote", ""),
                    q.get("text", ""),
                    q.get("source", ""),
                    q.get("source_type", "interview"),
                    q.get("reason", ""),
                    node.get("description", ""),
                ])
            if not node["quotes"]:
                ws.append(padded + ["", "", "", "", "", node.get("description", "")])
            return
        for ch in node.get("children", []):
            walk(ch, path_labels + [me])

    for top in rep["tree"]:
        walk(top, [])
    for lvl, ns in rep.get("unplaced", {}).items():
        pad_count = max(0, len(levels) - 1 - levels.index(lvl))
        for n in ns:
            walk(n, ["(Unplaced)"] * pad_count)

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
    widths = [26] * len(levels) + [10, 52, 16, 14, 34, 36]
    for idx, w in enumerate(widths, 1):
        col = ws.cell(row=1, column=idx).column_letter
        ws.column_dimensions[col].width = w

    # Sheet 2: Codebook
    ws_cb = wb.create_sheet("Codebook")
    style_header(ws_cb, ["ID", "Label", "Status", "Version", "Definition", "Use When", "Do Not Use When"])
    for c in rep["codebook"]:
        ws_cb.append([c.get("id"), c.get("label"), c.get("status"), c.get("version"),
                      c.get("definition"), c.get("use_when"), c.get("not_when")])
    for row in ws_cb.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
    for idx, w in enumerate([10, 26, 12, 10, 44, 34, 34], 1):
        ws_cb.column_dimensions[ws_cb.cell(row=1, column=idx).column_letter].width = w

    # Sheet 3: Memos
    ws_m = wb.create_sheet("Memos")
    style_header(ws_m, ["ID", "Kind", "Level", "By", "About", "Text"])
    for m in rep["memos"]:
        ws_m.append([m.get("id"), m.get("kind"), m.get("level"), m.get("by"), ", ".join(m.get("about", [])), m.get("text")])
    for row in ws_m.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
    for idx, w in enumerate([10, 14, 12, 18, 22, 68], 1):
        ws_m.column_dimensions[ws_m.cell(row=1, column=idx).column_letter].width = w

    # Sheet 4: Summary
    ws_s = wb.create_sheet("Summary")
    style_header(ws_s, ["Field", "Value"])
    it = rep["intent"]
    for k, v in (
        ("Run", rep["run"]),
        ("Research Question", it.get("research_question", "")),
        ("Method", rep["method"]),
        ("Stance", it.get("stance", "")),
        ("Status", rep["status"]),
        ("Events", rep["events"]),
        ("State Hash", rep["state_hash"]),
    ):
        ws_s.append([k, v])
    ws_s.column_dimensions["A"].width = 22
    ws_s.column_dimensions["B"].width = 80

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


# ---------------------------------------------------------------------------
# Publication-grade Gioia Data Structure Figure (SVG / optional PNG)
# ---------------------------------------------------------------------------


def to_figure_svg(rep: dict, paper_terms: bool = False, level_names: str | dict | None = None) -> str:
    """Render a publication-style left-to-right Gioia data-structure SVG diagram."""
    levels = rep["levels"]
    if len(levels) < 2:
        raise QlsError("Need at least 2 hierarchy levels to draw a data-structure figure.")
    headers = _level_titles(rep, paper_terms=paper_terms, level_names=level_names)
    e = html.escape

    # Flatten leaves in tree order (bottom-up levels: 0=left, 1=middle, 2=right)
    leaves: list[tuple[dict, dict | None, dict | None]] = []
    if len(levels) >= 3:
        for d in rep["tree"]:
            for t in d.get("children", []):
                for c in t.get("children", []):
                    leaves.append((c, t, d))
        for t in rep.get("unplaced", {}).get(levels[1], []):
            for c in t.get("children", []):
                leaves.append((c, t, None))
        for c in rep.get("unplaced", {}).get(levels[0], []):
            leaves.append((c, None, None))
    else:
        for t in rep["tree"]:
            for c in t.get("children", []):
                leaves.append((c, t, None))
        for c in rep.get("unplaced", {}).get(levels[0], []):
            leaves.append((c, None, None))

    if not leaves:
        raise QlsError("No codes/concepts in this run yet to draw a figure.")

    col_w = 290
    gap_x = 95
    pad_x = 28
    top_y = 64
    row_gap = 12
    box_pad_y = 8
    line_h = 15

    # Compute each leaf box height and position
    placed_l0: list[dict] = []
    y = top_y
    for c, t, d in leaves:
        lines = textwrap.wrap(f"{c['id']}: {c['label']}", width=36)[:3] or [c["id"]]
        h = max(36, len(lines) * line_h + box_pad_y * 2)
        placed_l0.append({"node": c, "t": t, "d": d, "lines": lines, "x": pad_x, "y": y, "w": col_w, "h": h})
        y += h + row_gap

    # Group mid-level (theme / category) spans vertically across their children
    def span_boxes(parent_key: str, child_boxes: list[dict], x: int) -> list[dict]:
        groups: dict[str, dict] = {}
        order: list[str] = []
        for cb in child_boxes:
            p = cb[parent_key]
            if not p:
                continue
            pid = p["id"]
            if pid not in groups:
                groups[pid] = {"node": p, "children": []}
                order.append(pid)
            groups[pid]["children"].append(cb)
        out = []
        for pid in order:
            g = groups[pid]
            ch = g["children"]
            y0, y1 = min(b["y"] for b in ch), max(b["y"] + b["h"] for b in ch)
            lines = textwrap.wrap(f"{g['node']['id']}: {g['node']['label']}", width=34)[:4]
            min_h = max(40, len(lines) * line_h + box_pad_y * 2)
            cy = (y0 + y1) / 2
            bh = max(min_h, min(y1 - y0, min_h + 16))
            out.append({"node": g["node"], "lines": lines, "x": x, "y": cy - bh / 2, "w": col_w, "h": bh, "children": ch})
        return out

    x1 = pad_x + col_w + gap_x
    placed_l1 = span_boxes("t", placed_l0, x1)

    placed_l2: list[dict] = []
    if len(levels) >= 3:
        x2 = x1 + col_w + gap_x
        l1_by_id = {b["node"]["id"]: b for b in placed_l1}
        d_groups: dict[str, dict] = {}
        d_order: list[str] = []
        for c, t, d in leaves:
            if not d or not t or t["id"] not in l1_by_id:
                continue
            if d["id"] not in d_groups:
                d_groups[d["id"]] = {"node": d, "children": []}
                d_order.append(d["id"])
            tb = l1_by_id[t["id"]]
            if tb not in d_groups[d["id"]]["children"]:
                d_groups[d["id"]]["children"].append(tb)
        for did in d_order:
            g = d_groups[did]
            ch = g["children"]
            y0, y1 = min(b["y"] for b in ch), max(b["y"] + b["h"] for b in ch)
            lines = textwrap.wrap(f"{g['node']['id']}: {g['node']['label']}", width=32)[:4]
            bh = max(46, len(lines) * line_h + box_pad_y * 2)
            cy = (y0 + y1) / 2
            placed_l2.append({"node": g["node"], "lines": lines, "x": x2, "y": cy - bh / 2, "w": col_w, "h": bh, "children": ch})

    total_cols = 3 if placed_l2 else 2
    width = pad_x * 2 + total_cols * col_w + (total_cols - 1) * gap_x
    height = int(max([b["y"] + b["h"] for b in placed_l0 + placed_l1 + placed_l2] + [120]) + 32)

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        "<style>",
        "text{font-family:Arial,Helvetica,sans-serif;fill:#111827}",
        ".hdr{font-size:14px;font-weight:700;fill:#0f172a}",
        ".lbl{font-size:12px}",
        ".box0{fill:#f8fafc;stroke:#334155;stroke-width:1.2;rx:6}",
        ".box1{fill:#fefce8;stroke:#854d0e;stroke-width:1.3;rx:6}",
        ".box2{fill:#f5f3ff;stroke:#5b21b6;stroke-width:1.6;rx:6}",
        ".edge{fill:none;stroke:#64748b;stroke-width:1.2}",
        "</style>",
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
    ]

    for idx, hdr in enumerate(headers[:total_cols]):
        hx = pad_x + idx * (col_w + gap_x) + col_w / 2
        svg.append(f'<text class="hdr" x="{hx}" y="34" text-anchor="middle">{e(hdr)}</text>')
        svg.append(f'<line x1="{pad_x + idx * (col_w + gap_x)}" y1="44" x2="{pad_x + idx * (col_w + gap_x) + col_w}" y2="44" stroke="#cbd5e1" stroke-width="1"/>')

    # Edges
    for parent_list in (placed_l1, placed_l2):
        for pb in parent_list:
            px, py = pb["x"], pb["y"] + pb["h"] / 2
            for cb in pb["children"]:
                cx, cy = cb["x"] + cb["w"], cb["y"] + cb["h"] / 2
                mx = (cx + px) / 2
                svg.append(f'<path class="edge" d="M {cx:.1f},{cy:.1f} C {mx:.1f},{cy:.1f} {mx:.1f},{py:.1f} {px:.1f},{py:.1f}"/>')

    def draw_box(b: dict, cls: str) -> None:
        svg.append(f'<rect class="{cls}" x="{b["x"]:.1f}" y="{b["y"]:.1f}" width="{b["w"]}" height="{b["h"]:.1f}" rx="6"/>')
        ty = b["y"] + (b["h"] - len(b["lines"]) * line_h) / 2 + 12
        for i, ln in enumerate(b["lines"]):
            svg.append(f'<text class="lbl" x="{b["x"] + 10:.1f}" y="{ty + i * line_h:.1f}">{e(ln)}</text>')

    for b in placed_l0:
        draw_box(b, "box0")
    for b in placed_l1:
        draw_box(b, "box1")
    for b in placed_l2:
        draw_box(b, "box2")

    svg.append("</svg>")
    return "\n".join(svg)


def write_figure(rep: dict, out_path: str | Path, paper_terms: bool = False,
                 level_names: str | dict | None = None) -> Path:
    """Write Gioia data structure figure as SVG (or PNG via Pillow/cairosvg if requested)."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    svg = to_figure_svg(rep, paper_terms=paper_terms, level_names=level_names)
    if out.suffix.lower() == ".svg":
        out.write_text(svg, encoding="utf-8")
        return out
    if out.suffix.lower() == ".png":
        try:
            import cairosvg  # type: ignore

            cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(out))
            return out
        except ImportError:
            # Also save SVG alongside so the user always gets a vector copy
            svg_path = out.with_suffix(".svg")
            svg_path.write_text(svg, encoding="utf-8")
            # Try rendering via Edge headless on Windows if available
            for exe in (
                Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            ):
                if exe.exists():
                    import subprocess

                    html_wrap = out.with_suffix(".tmp.html")
                    html_wrap.write_text(f"<!doctype html><html><body style='margin:0'>{svg}</body></html>", encoding="utf-8")
                    try:
                        subprocess.run(
                            [str(exe), "--headless", "--disable-gpu", f"--screenshot={out}", "--window-size=1400,1200", str(html_wrap)],
                            capture_output=True, timeout=30,
                        )
                    finally:
                        html_wrap.unlink(missing_ok=True)
                    if out.exists() and out.stat().st_size > 0:
                        return out
            raise QlsError(f"PNG conversion needs cairosvg or headless Edge; saved vector SVG at {svg_path} instead.")
    raise QlsError(f"Unsupported figure extension {out.suffix!r}; use .svg or .png.")


# ---------------------------------------------------------------------------
# REFI-QDA (.qdpx) export for MAXQDA / NVivo / ATLAS.ti
# ---------------------------------------------------------------------------


def export_qdpx(project, run_id: str, out_path: str | Path, paper_terms: bool = False,
                level_names: str | dict | None = None) -> Path:
    """Export a GOS run as a REFI-QDA 1.0 ``.qdpx`` archive for MAXQDA."""
    from .report import build as build_report
    from .session import Session

    s = Session(project, run_id, "reviewer:export")
    rep = build_report(s)
    r = s.run
    srcs = {sid: project.ledger.source(sid, v) for sid, v in r["config"]["sources"].items()}
    ns = "urn:QDA-XML:project:1.0"
    ET.register_namespace("", ns)

    def qtag(name: str) -> str:
        return f"{{{ns}}}{name}"

    proj_el = ET.Element(qtag("Project"), {"name": f"{project.cfg('project', 'name', project.root.name)} - {run_id}",
                                           "origin": "Gioia-on-steroids", "creatingUserGUID": str(uuid.uuid4())})
    user_guid = str(uuid.uuid5(uuid.NAMESPACE_DNS, "gos:researcher"))
    users_el = ET.SubElement(proj_el, qtag("Users"))
    ET.SubElement(users_el, qtag("User"), {"guid": user_guid, "name": "GOS Analyst"})

    cb_el = ET.SubElement(proj_el, qtag("CodeBook"))
    codes_el = ET.SubElement(cb_el, qtag("Codes"))
    code_guids: dict[str, str] = {}

    def add_code_node(parent_el: ET.Element, node: dict) -> None:
        gid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"gos:{run_id}:{node['id']}"))
        code_guids[node["id"]] = gid
        c_el = ET.SubElement(parent_el, qtag("Code"), {
            "guid": gid,
            "name": f"{node['id']} {node['label']}",
            "isCodable": "true",
        })
        if node.get("description"):
            d_el = ET.SubElement(c_el, qtag("Description"))
            d_el.text = node["description"]
        for ch in node.get("children", []):
            add_code_node(c_el, ch)

    for top in rep["tree"]:
        add_code_node(codes_el, top)
    for lvl, ns_list in rep.get("unplaced", {}).items():
        for n in ns_list:
            add_code_node(codes_el, n)

    # Collect selections per source using exact character offsets from TypeDB
    leaves = [x for t in rep["tree"] for x in _leaves(t)] + [
        x for ns_list in rep.get("unplaced", {}).values() for n in ns_list for x in _leaves(n)
    ]
    selections_by_source: dict[str, list[dict]] = {sid: [] for sid in srcs}
    for leaf in leaves:
        c_guid = code_guids.get(leaf["id"])
        if not c_guid:
            continue
        for q in leaf.get("quotes", []):
            sid = q.get("source")
            if sid in selections_by_source and q.get("start") is not None and q.get("end") is not None:
                selections_by_source[sid].append({
                    "quote_id": q.get("quote", ""),
                    "start": int(q["start"]),
                    "end": int(q["end"]),
                    "code_guid": c_guid,
                })

    sources_el = ET.SubElement(proj_el, qtag("Sources"))
    ts_now = now()
    text_files: dict[str, str] = {}
    for sid, src in sorted(srcs.items()):
        s_guid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"gos:src:{sid}"))
        fname = f"{sid}.txt"
        text_files[f"sources/{fname}"] = src["text"]
        ts_el = ET.SubElement(sources_el, qtag("TextSource"), {
            "guid": s_guid,
            "name": sid,
            "plainTextPath": f"internal://{fname}",
            "creatingUser": user_guid,
            "creationDateTime": ts_now,
        })
        for sel in selections_by_source.get(sid, []):
            sel_guid = str(uuid.uuid4())
            ps_el = ET.SubElement(ts_el, qtag("PlainTextSelection"), {
                "guid": sel_guid,
                "name": sel["quote_id"] or f"{sel['start']}-{sel['end']}",
                "startPosition": str(sel["start"]),
                "endPosition": str(sel["end"]),
                "creatingUser": user_guid,
                "creationDateTime": ts_now,
            })
            cod_el = ET.SubElement(ps_el, qtag("Coding"), {
                "guid": str(uuid.uuid4()),
                "creatingUser": user_guid,
                "creationDateTime": ts_now,
            })
            ET.SubElement(cod_el, qtag("CodeRef"), {"targetGUID": sel["code_guid"]})

    xml_bytes = io.BytesIO()
    ET.ElementTree(proj_el).write(xml_bytes, encoding="utf-8", xml_declaration=True)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.qde", xml_bytes.getvalue())
        for rel_path, content in text_files.items():
            zf.writestr(rel_path, content.encode("utf-8"))
    return out
