"""The voltage and current charts on the statistics page must draw a missing value as a gap, never as zero."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HARNESS = r"""
let calls = [];
const handlers = [];
function el(t, a) {
  const o = {t, a, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; },
             addEventListener(ev, fn) { handlers.push(fn); }, set textContent(v) { this.text = v; }};
  calls.push(o);
  return o;
}
const hdr = {innerHTML: ''};
const document = {getElementById() { return hdr; }};
%SRC%
const svg = {getBoundingClientRect() { return {width: 960, left: 0}; }, setAttribute() {}, set innerHTML(v) {}};
const keys = ['v1', 'v2', 'v3'];
function rowsOf(n, missing) {
  const rows = [];
  for (let i = 0; i < n; i++) rows.push({label: String(i), v1: 230, v2: 231, v3: 232});
  for (const [i, k] of missing) rows[i][k] = null;
  return rows;
}
function run(rows) {
  calls = []; handlers.length = 0;
  drawMulti(svg, rows, keys, 'V', 'h', 220, 245);
  const paths = calls.filter(c => c.t === 'path').map(c => c.a.d);
  const dots = calls.filter(c => c.t === 'circle' && c.a.r === 1.8).length;
  const ys = paths.join(' ').match(/,([0-9.]+)/g);
  return {paths, dots, maxY: ys ? Math.max(...ys.map(x => Number(x.slice(1)))) : null};
}
const out = {};
// A: gaps in the middle and at the end, row 0 valid
const A = [3, 4, 5, 7, 8, 9].map(i => [i, 'v1']);
out.a = run(rowsOf(10, A));
out.header = hdr.innerHTML;
// B: the first row is missing, and L3 has no value at all
out.b = run(rowsOf(6, [[0, 'v1']].concat([0, 1, 2, 3, 4, 5].map(i => [i, 'v3']))));
// C: one single row
out.c = run(rowsOf(1, []));
// D: hover on a missing value and on a present value
const rowsD = rowsOf(10, A);
calls = []; handlers.length = 0;
drawMulti(svg, rowsD, keys, 'V', 'h', 220, 245);
const hover = calls.filter(c => c.t === 'circle' && c.a.r === 3.5);
const move = x => handlers[0]({clientX: x});
const xOf = i => 16 + (i / 9) * 888;
move(xOf(4)); out.hoverMissing = hover[0].attrs.opacity;
move(xOf(1)); out.hoverPresent = hover[0].attrs.opacity;
console.log(JSON.stringify(out));
"""


def drawmulti_source():
    with open(os.path.join(ROOT, "ui.html"), encoding="utf-8") as f:
        html = f.read()
    start = html.index("function drawMulti(")
    nxt = re.search(r"\n(async )?function ", html[start + 10:])
    return html[start:start + 10 + nxt.start()] if nxt else html[start:]


class DrawMultiGaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HARNESS.replace("%SRC%", drawmulti_source()))
            out = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out.stderr
        cls.res = json.loads(out.stdout)

    def test_gaps_break_the_line(self):
        a = self.res["a"]
        # L1: rows 0-2 form one line, row 6 is alone (a dot), rows 3-5 and 7-9 are gaps.
        self.assertEqual(a["paths"][0].count("M"), 2)
        self.assertEqual(a["dots"], 1)
        # L2 and L3 have no gap: one single line each.
        self.assertEqual(a["paths"][1].count("M"), 1)
        self.assertEqual(a["paths"][2].count("M"), 1)

    def test_nothing_is_drawn_at_zero(self):
        # The lowest point stays well above the bottom of the chart (height 210).
        self.assertLess(self.res["a"]["maxY"], 170)

    def test_missing_first_row_and_a_phase_without_data(self):
        b = self.res["b"]
        self.assertEqual(len(b["paths"]), 2)        # L3 has no points, so it has no line
        self.assertEqual(b["paths"][0].count("M"), 1)
        self.assertTrue(b["paths"][0].startswith("M"))

    def test_a_single_row_is_drawn_as_dots(self):
        self.assertEqual(self.res["c"]["paths"], [])
        self.assertEqual(self.res["c"]["dots"], 3)

    def test_header_shows_a_dash_for_a_missing_last_value(self):
        # The last row has no L1 value: the header must show '-', not '0.0'.
        self.assertIn('>-</span>', self.res["header"])
        self.assertNotIn('0.0', self.res["header"])

    def test_hover_shows_no_dot_for_a_missing_value(self):
        self.assertEqual(self.res["hoverMissing"], 0)
        self.assertEqual(self.res["hoverPresent"], 1)


if __name__ == "__main__":
    unittest.main()
