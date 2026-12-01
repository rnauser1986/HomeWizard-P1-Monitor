"""The charts of the power quality page have a time axis that fits the window. The page script runs in node with a made-up page."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from pq_page import PQ_HTML

CHARTS = ("svg-v", "svg-a", "svg-w", "svg-imb", "svg-dv")
BUCKET_MIN = {6: 1, 24: 1, 72: 5, 168: 15, 720: 60}

# Each scenario: the window in hours, the end of the series (UTC), the number of buckets (None: a full window), and the
# indexes of the buckets that are left out (a hole in the data).
SCENARIOS = {
    "full6": {"hours": 6, "end": "2026-12-01T09:00:00Z"},
    "full24": {"hours": 24, "end": "2026-12-01T09:00:00Z"},
    "full72": {"hours": 72, "end": "2026-12-01T09:00:00Z"},
    "full168": {"hours": 168, "end": "2026-12-01T09:00:00Z"},
    "full720": {"hours": 720, "end": "2026-12-01T09:00:00Z"},
    "one720": {"hours": 720, "end": "2026-12-01T09:00:00Z", "count": 1},
    "two720": {"hours": 720, "end": "2026-12-01T09:00:00Z", "count": 2},
    "one168": {"hours": 168, "end": "2026-12-01T09:00:00Z", "count": 1},
    "few72": {"hours": 72, "end": "2026-12-01T09:00:00Z", "count": 12},      # one hour of 5 minute buckets, no midnight in it
    "fall_back72": {"hours": 72, "end": "2026-10-26T09:00:00Z"},            # the clocks go back on 25 October
    "fall_back720": {"hours": 720, "end": "2026-11-02T09:00:00Z"},
    "spring_fwd24": {"hours": 24, "end": "2026-03-29T12:00:00Z"},
}

HARNESS = r"""
const vm = require('vm');
const fs = require('fs');
const js = fs.readFileSync(process.argv[2], 'utf8');
const scenarios = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const BUCKET_MIN = {6: 1, 24: 1, 72: 5, 168: 15, 720: 60};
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
const out = {};
(async () => {
  for (const [name, sc] of Object.entries(scenarios)) {
    const step = BUCKET_MIN[sc.hours] * 60000;
    const n = sc.count || Math.round(sc.hours * 60 / BUCKET_MIN[sc.hours]);
    const end = Date.parse(sc.end);
    const series = [];
    for (let i = n - 1; i >= 0; i--) {
      series.push({bucket_utc: new Date(end - i * step).toISOString().slice(0, 19) + 'Z',
        v1: 230, v2: 231, v3: 232, a1_max: 5, a2_max: 6, a3_max: 7, w_max: 2000, dv_max: 2});
    }
    payload = {hours: sc.hours, summary: {}, aggregates: {}, series, events: []};
    await globalThis.__load(sc.hours);
    const res = {};
    for (const id of ['svg-v', 'svg-a', 'svg-w', 'svg-imb', 'svg-dv']) res[id] = els[id].innerHTML;
    out[name] = res;
  }
  console.log(JSON.stringify(out));
})();
"""


def labels(svg):
    """The texts of the time axis: the texts that have a text-anchor (the labels of the value axis have none)."""
    return re.findall(r"text-anchor='(?:start|middle|end)'[^>]*>([^<]*)</text>", svg)


class TimeAxis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            js = PQ_HTML[PQ_HTML.index("<script>") + 8:PQ_HTML.index("</script>")]
            files = {"page.js": js, "h.js": HARNESS, "sc.json": json.dumps(SCENARIOS)}
            for name, text in files.items():
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    f.write(text)
            out = subprocess.run(["node", os.path.join(tmp, "h.js"), os.path.join(tmp, "page.js"), os.path.join(tmp, "sc.json")],
                                 capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        cls.res = json.loads(out.stdout)

    def test_every_chart_has_an_axis_in_every_window(self):
        for name, charts in self.res.items():
            for chart in CHARTS:
                self.assertTrue(labels(charts[chart]), f"no time axis on {chart} in {name}")

    def test_all_charts_have_the_same_labels(self):
        for name, charts in self.res.items():
            first = labels(charts["svg-v"])
            for chart in CHARTS[1:]:
                self.assertEqual(labels(charts[chart]), first, f"{chart} in {name}")

    def test_24_hours_shows_one_label_for_each_hour_in_local_time(self):
        found = labels(self.res["full24"]["svg-v"])
        # 09:00 UTC is 10:00 in Stockholm in December. The window is 24 hours long.
        self.assertIn("12:00", found)
        self.assertIn("00:00", found)
        self.assertGreaterEqual(len(found), 23)
        self.assertTrue(all(re.fullmatch(r"\d\d:00", t) for t in found), found)

    def test_72_hours_marks_midnight_with_the_date(self):
        found = labels(self.res["full72"]["svg-v"])
        self.assertIn("29/11 00:00", found)
        self.assertIn("01/12 00:00", found)
        self.assertIn("12:00", found)

    def test_one_week_shows_the_dates(self):
        found = labels(self.res["full168"]["svg-v"])
        self.assertTrue(any(re.search(r"\d\d/\d\d", t) for t in found), found)

    def test_one_month_has_one_label_for_each_day(self):
        found = labels(self.res["full720"]["svg-v"])
        self.assertIn("01/12", found)
        self.assertGreaterEqual(len(found), 29)
        self.assertLessEqual(len(found), 32)

    def test_a_window_with_too_few_buckets_still_gets_labels_at_its_ends(self):
        self.assertEqual(len(labels(self.res["one720"]["svg-v"])), 1)
        self.assertEqual(len(labels(self.res["two720"]["svg-v"])), 2)
        self.assertEqual(len(labels(self.res["one168"]["svg-v"])), 1)
        few = labels(self.res["few72"]["svg-v"])
        self.assertTrue(few and all(re.search(r"\d\d:\d\d", t) for t in few), few)

    def test_the_clock_going_back_keeps_the_days_right(self):
        # The clocks go back on 25 October 2026 (03:00 to 02:00). Midnight is still the start of the day.
        found = labels(self.res["fall_back72"]["svg-v"])
        self.assertIn("25/10 00:00", found)
        self.assertIn("26/10 00:00", found)
        month = labels(self.res["fall_back720"]["svg-v"])
        self.assertIn("25/10", month)
        self.assertIn("26/10", month)

    def test_the_clock_going_forward_has_no_label_for_the_missing_hour(self):
        # 29 March 2026: 02:00 does not exist. The labels go from 01:00 to 03:00.
        found = labels(self.res["spring_fwd24"]["svg-v"])
        self.assertIn("01:00", found)
        self.assertIn("03:00", found)
        self.assertNotIn("02:00", found)


if __name__ == "__main__":
    unittest.main()
