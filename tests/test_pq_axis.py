"""The charts of the power quality page have a time axis that fits the window. The page script runs in node with a made-up page."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from pq_page import PQ_HTML

HARNESS = r"""
const vm = require('vm');
const fs = require('fs');
const js = fs.readFileSync(process.argv[2], 'utf8');
const els = {};
const mk = id => new Proxy({innerHTML: '', textContent: '', style: {}, dataset: {}, classList: {toggle() {}}}, {
  get(t, k) { if (k in t) return t[k]; return () => mk(id + '.' + String(k)); },
  set(t, k, v) { t[k] = v; return true; }
});
globalThis.window = globalThis;
globalThis.document = {
  getElementById: id => (els[id] = els[id] || mk(id)),
  querySelectorAll: () => [], createElement: () => mk('new'), createElementNS: () => mk('ns'),
  body: {appendChild() {}}
};
let payload = null;
globalThis.fetch = async () => ({json: async () => payload});
vm.runInThisContext(js + '\n;globalThis.__load = loadPq;');
const BUCKET_MIN = {6: 1, 24: 1, 72: 5, 168: 15, 720: 60};
const out = {};
(async () => {
  for (const hours of [6, 24, 72, 168, 720]) {
    const step = BUCKET_MIN[hours] * 60000, n = Math.round(hours * 60 / BUCKET_MIN[hours]);
    const end = Date.parse('2026-12-01T09:00:00Z');
    const series = [];
    for (let i = n - 1; i >= 0; i--) {
      series.push({bucket_utc: new Date(end - i * step).toISOString().slice(0, 19) + 'Z',
        v1: 230, v2: 231, v3: 232, a1_max: 5, a2_max: 6, a3_max: 7, w_max: 2000, dv_max: 2});
    }
    payload = {hours, summary: {}, aggregates: {}, series, events: []};
    await globalThis.__load(hours);
    const res = {};
    for (const id of ['svg-v', 'svg-a', 'svg-w', 'svg-imb', 'svg-dv']) res[id] = els[id].innerHTML;
    out[hours] = res;
  }
  console.log(JSON.stringify(out));
})();
"""


def labels(svg):
    """The texts of the time axis: the texts that have a text-anchor (the labels of the value axis have none)."""
    return re.findall(r"text-anchor='(?:start|middle|end)'[^>]*>([^<]+)</text>", svg)


class TimeAxis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            js = PQ_HTML[PQ_HTML.index("<script>") + 8:PQ_HTML.index("</script>")]
            with open(os.path.join(tmp, "page.js"), "w", encoding="utf-8") as f:
                f.write(js)
            with open(os.path.join(tmp, "h.js"), "w", encoding="utf-8") as f:
                f.write(HARNESS)
            out = subprocess.run(["node", os.path.join(tmp, "h.js"), os.path.join(tmp, "page.js")],
                                 capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        cls.res = json.loads(out.stdout)

    def test_every_chart_has_an_axis(self):
        for hours, charts in self.res.items():
            for chart, svg in charts.items():
                self.assertTrue(labels(svg), f"no time axis on {chart} for {hours} h")

    def test_24_hours_shows_one_label_for_each_hour_in_local_time(self):
        found = labels(self.res["24"]["svg-v"])
        # 09:00 UTC is 10:00 in Stockholm in December. The window is 24 hours long.
        self.assertIn("12:00", found)
        self.assertIn("00:00", found)
        self.assertGreaterEqual(len(found), 23)
        self.assertTrue(all(re.fullmatch(r"\d\d:00", t) for t in found), found)

    def test_72_hours_marks_midnight_with_the_date(self):
        found = labels(self.res["72"]["svg-v"])
        self.assertIn("29/11 00:00", found)
        self.assertIn("01/12 00:00", found)
        self.assertIn("12:00", found)

    def test_one_week_and_one_month_show_dates(self):
        for hours in ("168", "720"):
            found = labels(self.res[hours]["svg-v"])
            self.assertTrue(any(re.search(r"\d\d/\d\d", t) for t in found), (hours, found))
        self.assertIn("01/12", labels(self.res["720"]["svg-v"]))

    def test_the_axis_does_not_crowd_the_chart(self):
        for hours, charts in self.res.items():
            self.assertLessEqual(len(labels(charts["svg-v"])), 40, hours)


if __name__ == "__main__":
    unittest.main()
