"""The voltage and current charts on the statistics page must draw a missing value as a gap, never as zero."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HARNESS = r"""
const calls = [];
function el(t, a) { const o = {t, a, setAttribute() {}, addEventListener() {}, set textContent(v) {}}; calls.push(o); return o; }
const document = {getElementById() { return {innerHTML: ''}; }};
%SRC%
const svg = {getBoundingClientRect() { return {width: 960, left: 0}; }, setAttribute() {}, set innerHTML(v) {}};
const rows = [];
for (let i = 0; i < 10; i++) rows.push({label: String(i), v1: 230, v2: 231, v3: 232});
for (const i of [3, 4, 5, 7, 8, 9]) rows[i].v1 = null;
drawMulti(svg, rows, ['v1', 'v2', 'v3'], 'V', 'h', 220, 245);
const paths = calls.filter(c => c.t === 'path').map(c => c.a.d);
const dots = calls.filter(c => c.t === 'circle' && c.a.r === 1.8).length;
const ys = paths.join(' ').match(/,([0-9.]+)/g).map(x => Number(x.slice(1)));
console.log(JSON.stringify({paths, dots, maxY: Math.max(...ys)}));
"""


class DrawMultiGaps(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_missing_values_are_gaps(self):
        with open(os.path.join(ROOT, "ui.html"), encoding="utf-8") as f:
            html = f.read()
        start = html.index("function drawMulti(")
        nxt = html.find("\nfunction ", start + 10)
        src = html[start:nxt if nxt != -1 else len(html)]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HARNESS.replace("%SRC%", src))
            out = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        res = json.loads(out.stdout)
        # L1: rows 0-2 form one line, row 6 is alone (a dot), rows 3-5 and 7-9 are gaps.
        self.assertEqual(res["paths"][0].count("M"), 2)
        self.assertEqual(res["dots"], 1)
        # The other two phases have no gap: one single line each.
        self.assertEqual(res["paths"][1].count("M"), 1)
        self.assertEqual(res["paths"][2].count("M"), 1)
        # Nothing is drawn at zero: the lowest point stays well above the bottom of the chart (height 210).
        self.assertLess(res["maxY"], 170)


if __name__ == "__main__":
    unittest.main()
