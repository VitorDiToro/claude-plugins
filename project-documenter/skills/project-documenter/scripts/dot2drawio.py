#!/usr/bin/env python3
"""Turn a Graphviz diagram into an editable draw.io file, keeping the layout Graphviz computed.

Usage: python3 dot2drawio.py IN.dot OUT.drawio [--force]
Exit:  0 ok, 1 OUT exists (use --force) or Graphviz failed, 2 unsupported feature
"""
import argparse
import html
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = "1"
WRAP = "whiteSpace=wrap;html=1;"
SHAPES = {
    "box": WRAP, "rect": WRAP, "rectangle": WRAP, "square": WRAP,
    "cylinder": "shape=cylinder3;boundedLbl=1;size=8;" + WRAP,
    "ellipse": "ellipse;" + WRAP, "oval": "ellipse;" + WRAP, "circle": "ellipse;" + WRAP,
    "diamond": "rhombus;" + WRAP,
    "note": "shape=note;size=10;" + WRAP,
    "plaintext": "text;align=center;verticalAlign=middle;" + WRAP,
    "plain": "text;align=center;verticalAlign=middle;" + WRAP,
    "none": "text;align=center;verticalAlign=middle;" + WRAP,
}
BOXES = {"box", "rect", "rectangle", "square"}


class Unsupported(Exception):
    pass


def styles(obj):
    return {s.strip() for s in obj.get("style", "").split(",")}


def label(obj, what):
    """The text Graphviz drew, as draw.io HTML. Escapes, entities and \\N are already resolved."""
    lines = [op["text"] for op in obj.get("_ldraw_", []) if op["op"] == "T"]
    if re.search(r"<[a-zA-Z/][^>]*>", obj.get("label", "")) and "<" not in "".join(lines):
        raise Unsupported(f"HTML label on {what}: use a plain label")
    return "<br>".join(html.escape(line, quote=False) for line in lines)


def color(obj, op, default):
    """First pen ('c') or fill ('C') color Graphviz used, as #rrggbb."""
    return next((o["color"][:7] for o in obj.get("_draw_", []) if o["op"] == op and "color" in o), default)


def font(obj):
    ops = obj.get("_ldraw_", [])
    size = next((o["size"] for o in ops if o["op"] == "F"), 12)
    ink = next((o["color"][:7] for o in ops if o["op"] == "c"), "#000000")
    return f"fontSize={size:g};fontColor={ink};"


def points(pos):
    """The curve's control points, without the arrow tips ('s,x,y' and 'e,x,y')."""
    return [tuple(map(float, p.split(","))) for p in pos.split() if p[0] not in "se"]


def waypoints(pts):
    """Points that keep the detour of a curved edge. A nearly straight edge needs none."""
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    if length and max(abs((x1 - x0) * (y0 - y) - (x0 - x) * (y1 - y0)) / length for x, y in pts) < 5:
        return []
    if len(pts) == 4:
        return [tuple((a + 3 * b + 3 * c + d) / 8 for a, b, c, d in zip(*pts))]
    return pts[3:-1:3]


def middle(path):
    """The point halfway along a polyline, where draw.io anchors an edge label."""
    lengths = [((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 for (ax, ay), (bx, by) in zip(path, path[1:])]
    left = sum(lengths) / 2
    for (ax, ay), (bx, by), length in zip(path, path[1:], lengths):
        if length and left <= length:
            return ax + (bx - ax) * left / length, ay + (by - ay) * left / length
        left -= length
    return path[0]


def convert(graph, page_name):
    objects = {o["_gvid"]: o for o in graph.get("objects", [])}
    clusters = {i: o for i, o in objects.items() if o["name"].startswith("cluster") and "bb" in o}
    height = float(graph["bb"].split(",")[3])

    def cluster_box(o):
        x0, y0, x1, y1 = map(float, o["bb"].split(","))
        return x0, height - y1, x1 - x0, y1 - y0

    # Innermost cluster of each node and of each cluster: the smallest one that lists it.
    owner = {}
    for i, o in sorted(clusters.items(), key=lambda kv: -cluster_box(kv[1])[2] * cluster_box(kv[1])[3]):
        for child in o.get("nodes", []) + o.get("subgraphs", []):
            owner[child] = i

    mxfile = ET.Element("mxfile", host="project-documenter")
    diagram = ET.SubElement(mxfile, "diagram", id="page-1", name=page_name)
    model = ET.SubElement(diagram, "mxGraphModel", grid="1", gridSize="10", guides="1", tooltips="1", connect="1",
                          arrows="1", fold="1", page="0", pageScale="1", math="0", shadow="0")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id=ROOT, parent="0")

    def add_box(gvid, cell_id, value, css, box):
        x, y, w, h = box
        parent = ROOT
        if gvid in owner:
            parent = f"group-{clusters[owner[gvid]]['name']}"
            px, py, _, _ = cluster_box(clusters[owner[gvid]])
            x, y = x - px, y - py
        cell = ET.SubElement(root, "mxCell", id=cell_id, value=value, style=css, vertex="1", parent=parent)
        ET.SubElement(cell, "mxGeometry", {"x": f"{x:.2f}", "y": f"{y:.2f}", "width": f"{w:.2f}",
                                           "height": f"{h:.2f}", "as": "geometry"})

    def by_area(kv):
        return -cluster_box(kv[1])[2] * cluster_box(kv[1])[3]

    for gvid, o in sorted(clusters.items(), key=by_area):
        rounded = int("rounded" in styles(o))
        justify = "align=left;spacingLeft=6;" if o.get("labeljust") == "l" else ""
        add_box(gvid, f"group-{o['name']}", label(o, f"cluster '{o['name']}'"),
                f"rounded={rounded};arcSize=4;container=1;collapsible=0;verticalAlign=top;{justify}{WRAP}"
                f"fillColor={color(o, 'C', 'none')};strokeColor={color(o, 'c', '#000000')};{font(o)}",
                cluster_box(o))

    hidden = set()
    for gvid, o in objects.items():
        if "pos" not in o:
            continue
        if "invis" in styles(o):
            hidden.add(gvid)
            continue
        shape = o.get("shape", "ellipse")
        if shape not in SHAPES:
            raise Unsupported(f"shape '{shape}' on node '{o['name']}': use one of {', '.join(sorted(SHAPES))}")
        cx, cy = map(float, o["pos"].split(","))
        w, h = float(o["width"]) * 72, float(o["height"]) * 72
        css = SHAPES[shape]
        if shape in BOXES:
            css = f"rounded={int('rounded' in styles(o))};" + css
        if not css.startswith("text;"):
            css += f"fillColor={color(o, 'C', 'none')};strokeColor={color(o, 'c', '#000000')};"
        if "dashed" in styles(o):
            css += "dashed=1;"
        add_box(gvid, f"node-{o['name']}", label(o, f"node '{o['name']}'"), css + font(o),
                (cx - w / 2, height - cy - h / 2, w, h))

    groups = {o["name"]: f"group-{o['name']}" for o in clusters.values()}
    for e in graph.get("edges", []):
        if "invis" in styles(e) or e["tail"] in hidden or e["head"] in hidden:
            continue
        tail, head = objects[e["tail"]]["name"], objects[e["head"]]["name"]
        what = f"edge '{tail} -> {head}'"
        for attr in ("headlabel", "taillabel", "xlabel"):
            if e.get(attr):
                raise Unsupported(f"{attr} on {what}: use label")
        direction = e.get("dir", "forward" if graph.get("directed", True) else "none")
        css = (f"html=1;endArrow={'classic' if direction in ('forward', 'both') else 'none'};"
               f"startArrow={'classic' if direction in ('back', 'both') else 'none'};"
               f"strokeColor={color(e, 'c', '#000000')};strokeWidth={float(e.get('penwidth', 1)):g};{font(e)}"
               "labelBackgroundColor=#ffffff;")
        if styles(e) & {"dashed", "dotted"}:
            css += "dashed=1;"
        curve = points(e["pos"])
        bends = waypoints(curve)
        if bends:
            css += "curved=1;"
        cell = ET.SubElement(root, "mxCell", id=f"edge-{e['_gvid']}", value=label(e, what), style=css, edge="1",
                             parent=ROOT, source=groups.get(e.get("ltail"), f"node-{tail}"),
                             target=groups.get(e.get("lhead"), f"node-{head}"))
        geometry = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        if "lp" in e and e.get("label"):
            mx, my = middle([curve[0], *bends, curve[-1]])
            lx, ly = map(float, e["lp"].split(","))
            ET.SubElement(geometry, "mxPoint", {"x": f"{lx - mx:.2f}", "y": f"{my - ly:.2f}", "as": "offset"})
        if bends:
            array = ET.SubElement(geometry, "Array", {"as": "points"})
            for x, y in bends:
                ET.SubElement(array, "mxPoint", x=f"{x:.2f}", y=f"{height - y:.2f}")

    ET.indent(mxfile)
    return ET.tostring(mxfile, encoding="unicode") + "\n"


def main():
    ap = argparse.ArgumentParser(description="Convert a Graphviz .dot file to an editable .drawio file.")
    ap.add_argument("source", type=Path)
    ap.add_argument("target", type=Path)
    ap.add_argument("--force", action="store_true", help="overwrite TARGET, losing any edit made in draw.io")
    args = ap.parse_args()
    if args.target.exists() and not args.force:
        print(f"error: {args.target} exists and may have been edited. Use --force to replace it.", file=sys.stderr)
        return 1
    dot = subprocess.run(["dot", "-Tjson", str(args.source)], capture_output=True, text=True)
    if dot.returncode != 0:
        print(f"error: Graphviz failed on {args.source}\n{dot.stderr}", file=sys.stderr)
        return 1
    try:
        xml = convert(json.loads(dot.stdout), args.source.stem)
    except Unsupported as exc:
        print(f"error: {args.source}: unsupported {exc}", file=sys.stderr)
        return 2
    args.target.write_text(xml, encoding="utf-8")
    print(args.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
