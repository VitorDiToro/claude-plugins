"""Tests for dot2drawio.py. They run the real Graphviz, so positions are the ones users get."""
import html
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from itertools import combinations
from pathlib import Path

from tests.helpers import FIXTURE, SCRIPTS

SCRIPT = SCRIPTS / "dot2drawio.py"


class Diagram:
    """A converted diagram, with lookups by Graphviz name."""

    def __init__(self, path):
        self.root = ET.parse(path).getroot()
        self.cells = {c.get("id"): c for c in self.root.iter("mxCell")}

    def node(self, name):
        return self.cells[f"node-{name}"]

    def cluster(self, name):
        return self.cells[f"group-{name}"]

    def box(self, cell):
        """Absolute x, y, width, height of a cell."""
        g = cell.find("mxGeometry")
        x, y, w, h = (float(g.get(k, 0)) for k in ("x", "y", "width", "height"))
        parent = self.cells.get(cell.get("parent"))
        if parent is not None and parent.get("id") not in ("0", "1"):
            px, py, _, _ = self.box(parent)
            x, y = x + px, y + py
        return x, y, w, h

    def edges(self):
        return [c for c in self.cells.values() if c.get("edge") == "1"]


def style(cell):
    return dict(p.partition("=")[::2] for p in cell.get("style").split(";") if p)


class Dot2DrawioTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def cli(self, dot_text, *args):
        src = self.tmp / "in.dot"
        src.write_text(dot_text, encoding="utf-8")
        self.out = self.tmp / "out.drawio"
        return subprocess.run([sys.executable, str(SCRIPT), str(src), str(self.out), *args],
                              capture_output=True, text=True)

    def convert(self, dot_text):
        r = self.cli(dot_text)
        self.assertEqual(r.returncode, 0, r.stderr)
        return Diagram(self.out)

    def test_file_has_the_structure_drawio_expects(self):
        d = self.convert("digraph { a -> b }")
        self.assertEqual(d.root.tag, "mxfile")
        cells = list(d.root.find("diagram/mxGraphModel/root"))
        self.assertEqual([c.get("id") for c in cells[:2]], ["0", "1"])

    def test_nodes_keep_graphviz_position_with_y_flipped(self):
        # Two stacked nodes of known size: 72x36pt boxes, 36pt apart, in a 72x108pt graph.
        d = self.convert('digraph { ranksep=0.5; margin=0; pad=0; node [shape=box fixedsize=true width=1 height=0.5]; top -> bottom }')
        for got, want in zip(d.box(d.node("top")), (0, 0, 72, 36)):
            self.assertAlmostEqual(got, want, delta=0.5)
        for got, want in zip(d.box(d.node("bottom")), (0, 72, 72, 36)):
            self.assertAlmostEqual(got, want, delta=0.5)

    def test_no_two_nodes_overlap(self):
        edges = " ".join(f"n{i} -> n{j};" for i in range(15) for j in (2 * i + 1, 2 * i + 2) if j < 15)
        d = self.convert("digraph { node [shape=box]; subgraph cluster_x { n1; n3; n4; } " + edges + " }")
        boxes = [d.box(d.node(f"n{i}")) for i in range(15)]
        for (ax, ay, aw, ah), (bx, by, bw, bh) in combinations(boxes, 2):
            apart = ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay
            self.assertTrue(apart, "boxes overlap")

    def test_nodes_are_children_of_innermost_cluster(self):
        d = self.convert('digraph { subgraph cluster_a { label=Outer; subgraph cluster_b { label=Inner; x } y } }')
        self.assertEqual(d.node("x").get("parent"), d.cluster("cluster_b").get("id"))
        self.assertEqual(d.node("y").get("parent"), d.cluster("cluster_a").get("id"))
        self.assertEqual(d.cluster("cluster_b").get("parent"), d.cluster("cluster_a").get("id"))
        cx, cy, cw, ch = d.box(d.cluster("cluster_b"))
        x, y, w, h = d.box(d.node("x"))
        self.assertTrue(cx <= x and cy <= y and x + w <= cx + cw and y + h <= cy + ch)

    def test_label_with_markup_characters_is_literal(self):
        d = self.convert('digraph { n [label="List<T> & co"] }')
        self.assertEqual(html.unescape(d.node("n").get("value")), "List<T> & co")
        self.assertIn("&lt;T&gt;", d.node("n").get("value"))

    def test_newline_becomes_br_and_default_label_is_the_name(self):
        d = self.convert('digraph { api [label="API\\nserver"]; plain }')
        self.assertEqual(d.node("api").get("value"), "API<br>server")
        self.assertEqual(d.node("plain").get("value"), "plain")

    def test_shapes_and_colors(self):
        d = self.convert('digraph { a [shape=box style="rounded,filled" fillcolor=lightblue color="#6c8ebf"]; '
                         'b [shape=cylinder]; c [shape=diamond]; d; e [shape=note]; f [shape=none] }')
        self.assertEqual(style(d.node("a"))["rounded"], "1")
        self.assertEqual(style(d.node("a"))["fillColor"], "#add8e6")
        self.assertEqual(style(d.node("a"))["strokeColor"], "#6c8ebf")
        self.assertEqual(style(d.node("b"))["shape"], "cylinder3")
        self.assertIn("rhombus", style(d.node("c")))
        self.assertIn("ellipse", style(d.node("d")))
        self.assertEqual(style(d.node("e"))["shape"], "note")
        self.assertIn("text", style(d.node("f")))

    def test_edge_keeps_label_direction_and_dash(self):
        d = self.convert('digraph { a -> b [label="reads", dir=both, style=dashed]; b -> c }')
        first, second = d.edges()
        self.assertEqual((first.get("source"), first.get("target"), first.get("value")), ("node-a", "node-b", "reads"))
        self.assertEqual((style(first)["startArrow"], style(first)["endArrow"]), ("classic", "classic"))
        self.assertEqual(style(first)["dashed"], "1")
        self.assertEqual((style(second)["startArrow"], style(second)["endArrow"]), ("none", "classic"))
        self.assertNotIn("dashed", style(second))

    def test_straight_edge_has_no_waypoints_and_detour_has(self):
        d = self.convert("digraph { node [shape=box]; a -> b -> c -> d; a -> d }")
        points = {(e.get("source"), e.get("target")): len(e.findall("mxGeometry/Array/mxPoint")) for e in d.edges()}
        self.assertEqual(points[("node-a", "node-b")], 0)
        self.assertGreater(points[("node-a", "node-d")], 0)

    def test_edge_label_sits_beside_the_line_as_graphviz_placed_it(self):
        d = self.convert('digraph { node [shape=box]; a -> b [label="a rather long label"]; b -> c }')
        labelled, plain = d.edges()
        offset = labelled.find("mxGeometry/mxPoint[@as='offset']")
        self.assertGreater(float(offset.get("x")), 20)               # half of the text width, to the right
        self.assertAlmostEqual(float(offset.get("y")), 0, delta=6)
        self.assertIsNone(plain.find("mxGeometry/mxPoint[@as='offset']"))

    def test_lhead_points_edge_at_cluster(self):
        d = self.convert('digraph { compound=true; subgraph cluster_s { x } a -> x [lhead=cluster_s] }')
        self.assertEqual(d.edges()[0].get("target"), d.cluster("cluster_s").get("id"))

    def test_left_justified_cluster_title(self):
        d = self.convert('digraph { subgraph cluster_a { label=Left; labeljust=l; x } subgraph cluster_b { label=Center; y } }')
        self.assertEqual(style(d.cluster("cluster_a"))["align"], "left")
        self.assertNotIn("align", style(d.cluster("cluster_b")))

    def test_invisible_helpers_are_left_out(self):
        d = self.convert('digraph { a; pad [style=invis]; a -> pad [style=invis] }')
        self.assertNotIn("node-pad", d.cells)
        self.assertEqual(d.edges(), [])

    def test_unsupported_features_are_named(self):
        for text, name in [('digraph { r [shape=record label="a|b"] }', "record"),
                           ("digraph { h [label=<<b>x</b>>] }", "HTML"),
                           ('digraph { a -> b [headlabel="1"] }', "headlabel")]:
            r = self.cli(text)
            self.assertEqual(r.returncode, 2, name)
            self.assertIn(name, r.stderr)
            self.assertFalse(self.out.exists())

    def test_existing_output_is_not_overwritten(self):
        self.cli("digraph { a }")
        self.out.write_text("edited by hand")
        self.assertEqual(self.cli("digraph { a }").returncode, 1)
        self.assertEqual(self.out.read_text(), "edited by hand")
        self.assertEqual(self.cli("digraph { a }", "--force").returncode, 0)
        self.assertIn("mxfile", self.out.read_text())

    def test_fixture_diagram_converts(self):
        d = self.convert((FIXTURE / "diagrams/flow.dot").read_text())
        self.assertEqual(d.node("api").get("parent"), d.cluster("cluster_app").get("id"))
        self.assertEqual(d.node("db").get("parent"), "1")


if __name__ == "__main__":
    unittest.main()
