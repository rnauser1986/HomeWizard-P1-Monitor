import ast
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.helpers import ROOT, fresh, make_db, utc_now


def pack(code):
    with open(os.path.join(ROOT, "lang", code + ".json"), encoding="utf-8") as f:
        return json.load(f)


def python_texts():
    """The first argument of every t("...") call in the program files."""
    found = set()
    for path in glob.glob(os.path.join(ROOT, "*.py")):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t" and node.args:
                if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    found.add(node.args[0].value)
    return found


class PackFileTests(unittest.TestCase):
    def setUp(self):
        self.i18n = fresh("i18n")

    def write(self, name, content):
        folder = tempfile.mkdtemp(prefix="hw-test-")
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(content)
        return folder

    def test_english_has_no_pack(self):
        self.assertEqual(self.i18n.load_pack("en"), ({}, None))

    def test_a_pack_is_read(self):
        folder = self.write("xx.json", '{"Day": "Dag"}')
        self.assertEqual(self.i18n.load_pack("xx", folder), ({"Day": "Dag"}, None))

    def test_a_missing_pack_stays_english_and_says_so(self):
        got, problem = self.i18n.load_pack("xx", tempfile.mkdtemp(prefix="hw-test-"))
        self.assertEqual(got, {})
        self.assertIn("no language pack", problem)

    def test_a_broken_pack_stays_english_and_says_so(self):
        for text in ("{not json", "[1, 2]", '{"a": 5}'):
            got, problem = self.i18n.load_pack("xx", self.write("xx.json", text))
            self.assertEqual(got, {}, text)
            self.assertIn("cannot be used", problem, text)

    def test_a_code_that_is_a_path_is_not_read(self):
        for code in ("../etc/passwd", "sv/../../x", "S V", ""):
            got, problem = self.i18n.load_pack(code)
            self.assertEqual(got, {}, code)
            self.assertIn("not a language code", problem, code)

    def test_a_text_that_would_break_a_page_is_left_out_and_logged(self):
        text = json.dumps({"Day": "it's", "Week": "a\\b", "Month": "<b>", "Year": "ok", ">Time<": ">Tid<", "Now": "x${y}", "Sat": "a\"b", "Sun": "`"})
        got, problem = self.i18n.load_pack("xx", self.write("xx.json", text))
        self.assertEqual(got, {"Year": "ok", ">Time<": ">Tid<"})
        self.assertIn("6 texts", problem)

    def test_the_two_packs_that_come_with_the_program_are_good(self):
        for code in ("en", "sv"):
            got, problem = self.i18n.load_pack(code)
            self.assertIsNone(problem, code)
        self.assertGreater(len(self.i18n.load_pack("sv")[0]), 40)


class TranslateTests(unittest.TestCase):
    def setUp(self):
        self.i18n = fresh("i18n")

    def test_a_text_that_is_not_in_the_pack_stays_english(self):
        self.assertEqual(self.i18n.t("Hello", pack={}), "Hello")
        self.assertEqual(self.i18n.t("Hello {n}", pack={}, n=3), "Hello 3")

    def test_a_text_with_fields_is_translated_and_filled(self):
        p = {"week {n}": "semana {n}"}
        self.assertEqual(self.i18n.t("week {n}", pack=p, n=48), "semana 48")

    def test_a_translation_with_a_wrong_field_gives_the_english_text(self):
        p = {"week {n}": "semana {x}"}
        self.assertEqual(self.i18n.t("week {n}", pack=p, n=48), "week 48")

    def test_a_word_is_not_replaced_inside_another_word(self):
        out = self.i18n.translate_page("Day getDay() Day2 'Day'", pack={"Day": "Dia"})
        self.assertEqual(out, "Dia getDay() Day2 'Dia'")

    def test_the_longest_text_wins(self):
        out = self.i18n.translate_page("Month SEK | Month", pack={"Month": "Mes", "Month SEK": "Mes SEK2"})
        self.assertEqual(out, "Mes SEK2 | Mes")

    def test_a_translation_is_not_translated_again(self):
        out = self.i18n.translate_page("a b", pack={"a": "b", "b": "c"})
        self.assertEqual(out, "b c")

    def test_an_empty_pack_leaves_the_page_alone(self):
        self.assertEqual(self.i18n.translate_page("Day", pack={}), "Day")


class SwedishPackTests(unittest.TestCase):
    def setUp(self):
        self.i18n = fresh("i18n")
        self.sv = pack("sv")

    def test_every_text_of_the_pack_is_used_somewhere(self):
        import pq_page
        sources = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read() + pq_page.PQ_HTML
        sources += sources.replace("SEK", "EUR")   # the text of the pages with HW_CURRENCY=EUR
        texts = python_texts() | {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"}
        for key in self.sv:
            self.assertTrue(key in sources or key in texts, f"not used: {key!r}")

    def test_every_text_the_program_translates_is_in_the_pack(self):
        for text in python_texts():
            self.assertIn(text, self.sv)

    def test_a_translation_has_the_same_fields_as_its_english_text(self):
        field = re.compile(r"\{(\w+)(?::[^}]*)?\}")
        for key, value in self.sv.items():
            self.assertEqual(sorted(field.findall(key)), sorted(field.findall(value)), key)

    def test_a_translation_fills_in_with_the_values_of_the_program(self):
        values = dict(limit=20.0, diff=3.0, peak=4.0, now=5.0, max=6.0, lowest=7.0, highest=8.0, phase=2, l1=1, l2=2, l3=3,
                      v1=230, v2=231, v3=232, mins=5, latest="x", n=7)
        for key in python_texts():
            self.assertNotEqual(self.i18n.t(key, pack=self.sv, **values), key.format(**values), key)

    def test_the_pages_are_translated_and_still_run(self):
        import pq_page
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        pages = {"ui": open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read(), "pq": pq_page.PQ_HTML}
        compiled = self.i18n.compile_pack(self.sv)
        for name, html in pages.items():
            out = self.i18n.translate_page(html, pack=self.sv, compiled=compiled)
            self.assertNotEqual(out, html, name)
            self.assertIn('lang="sv"', out)
            for i, script in enumerate(re.findall(r"<script>(.*?)</script>", out, re.S)):
                path = os.path.join(tempfile.mkdtemp(prefix="hw-test-"), f"{name}{i}.js")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(script)
                run = subprocess.run([node, "--check", path], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, f"{name} script {i}: {run.stderr[:300]}")

    def test_the_translated_pages_keep_every_id_and_every_function(self):
        import pq_page
        compiled = self.i18n.compile_pack(self.sv)
        for html in (open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read(), pq_page.PQ_HTML):
            out = self.i18n.translate_page(html, pack=self.sv, compiled=compiled)
            self.assertEqual(re.findall(r'id="([^"]+)"', out), re.findall(r'id="([^"]+)"', html))
            self.assertEqual(re.findall(r"function (\w+)", out), re.findall(r"function (\w+)", html))


class UseTests(unittest.TestCase):
    """The labels of the API and the pages follow the chosen pack."""

    def setUp(self):
        self.i18n = fresh("i18n")
        self.api = fresh("api_server")
        self.sv = pack("sv")
        patcher = mock.patch.object(self.api, "DB", make_db([{"ts": utc_now(), "w": 100.0, "kwh": 1.0}]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_english_is_the_default(self):
        with mock.patch.object(self.i18n, "PACK", {}):
            data = self.api.history("week", {})
        self.assertEqual([p["label"] for p in data["points"]][:2], ["Mon", "Tue"])
        self.assertRegex(data["week_label"], r"^week \d+$")

    def test_the_week_and_month_labels_follow_the_pack(self):
        with mock.patch.object(self.i18n, "PACK", self.sv):
            week = self.api.history("week", {})
            month = self.api.history("month", {})
        self.assertEqual([p["label"] for p in week["points"]], [self.sv[d] for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")])
        self.assertTrue(week["week_label"].startswith(self.sv["week {n}"].split("{")[0]))
        self.assertNotEqual(self.sv["May"], "May")
        self.assertEqual(month["points"][4]["label"].split()[0], self.sv["May"])
        self.assertEqual(month["points"][9]["label"].split()[0], self.sv["Oct"])

    def test_the_server_sends_the_page_in_the_chosen_language(self):
        with mock.patch.object(self.i18n, "PACK", self.sv), mock.patch.object(self.i18n, "_COMPILED", self.i18n.compile_pack(self.sv)):
            page = self.i18n.translate_page("<html lang=\"en\"><div>Week</div>")
        self.assertEqual(page, '<html lang="sv"><div>' + self.sv["Week"] + "</div>")

    def test_the_setting_is_read_from_the_environment(self):
        with mock.patch.dict(os.environ, {"HW_LANG": " SV "}):
            config = fresh("config")
            self.assertEqual(config.LANGUAGE, "sv")
        with mock.patch.dict(os.environ, {"HW_LANG": ""}):
            self.assertEqual(fresh("config").LANGUAGE, "en")
        fresh("config")


class CurrencyPageTests(unittest.TestCase):
    def tearDown(self):
        fresh("config")
        fresh("i18n")

    def page(self, env):
        with mock.patch.dict(os.environ, env):
            fresh("config")
            i18n = fresh("i18n")
            return i18n.translate_page("<b>Month SEK</b> d.day_sek+' SEK' MONTH SEK SEKTION")

    def test_euro_replaces_the_whole_word_sek(self):
        self.assertEqual(self.page({"HW_CURRENCY": "EUR", "HW_LANG": "en"}), "<b>Month EUR</b> d.day_sek+' EUR' MONTH EUR SEKTION")

    def test_swedish_euro_pages_use_the_euro_sign(self):
        page = self.page({"HW_CURRENCY": "EUR", "HW_LANG": "sv"})
        sv = pack("sv")
        self.assertEqual(page, f"<b>{sv['Month EUR']}</b> d.day_sek+' {sv['EUR']}' {sv['MONTH EUR']} SEKTION")

    def test_kronor_stay_as_they_were(self):
        self.assertEqual(self.page({"HW_CURRENCY": "SEK", "HW_LANG": "en"}), "<b>Month SEK</b> d.day_sek+' SEK' MONTH SEK SEKTION")
        sv = pack("sv")
        self.assertEqual(self.page({"HW_CURRENCY": "SEK", "HW_LANG": "sv"}), f"<b>{sv['Month SEK']}</b> d.day_sek+' {sv['SEK']}' {sv['MONTH SEK']} SEKTION")

    def test_a_bad_currency_is_in_the_problem_line(self):
        with mock.patch.dict(os.environ, {"HW_CURRENCY": "usd", "HW_LANG": "en"}):
            fresh("config")
            self.assertIn("HW_CURRENCY", fresh("i18n").PROBLEM)


if __name__ == "__main__":
    unittest.main()
