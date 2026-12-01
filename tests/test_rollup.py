import os
import sqlite3
import time
import unittest
from unittest import mock

from tests.helpers import fresh, make_db, timedelta, utc_now


def day_rows(now, days_ago, base_kwh):
    """Four rows in the middle of a day (UTC noon plus a few hours, so they are one local day in any time zone)."""
    noon = (now - timedelta(days=days_ago)).replace(hour=10, minute=0, second=0, microsecond=0)
    out = []
    for i, (w, v, a) in enumerate([(100.0, 230.0, 1.0), (200.0, 232.0, 4.0), (300.0, 234.0, 2.0), (400.0, 236.0, 3.0)]):
        out.append({"ts": noon + timedelta(minutes=10 * i), "w": w, "v1": v, "v2": v, "v3": v, "a1": a, "a2": a, "a3": a, "kwh": base_kwh + 0.5 * i})
    return out


class DayStatsTests(unittest.TestCase):
    def setUp(self):
        self.rollup = fresh("rollup")
        self.now = utc_now()
        self.path = make_db(day_rows(self.now, 3, 1000.0))
        self.conn = sqlite3.connect(self.path)
        self.addCleanup(self.conn.close)
        self.day = self.conn.execute("SELECT date(?, 'localtime')", ((self.now - timedelta(days=3)).replace(hour=10).isoformat(),)).fetchone()[0]

    def test_a_day_has_its_energy_voltage_current_and_standby(self):
        s = self.rollup.day_stats(self.conn.cursor(), self.day)
        self.assertEqual(s["kwh"], 1.5)
        self.assertEqual(s["v1_avg"], 233.0)
        self.assertEqual(s["a1_max"], 4.0)
        self.assertEqual(s["n_pos"], 4)
        self.assertEqual(s["sb_p15_w"], 100.0)   # the 15th percentile of 4 values is the lowest

    def test_a_day_without_rows_has_no_totals(self):
        self.assertIsNone(self.rollup.day_stats(self.conn.cursor(), "2001-01-01"))

    def test_imported_rows_are_left_out(self):
        self.conn.execute("INSERT INTO measurements (ts_utc, total_power_import_kwh, active_power_w, raw_json) VALUES (?, 9999, 5, '{\"source\": \"csv_import\"}')",
                          ((self.now - timedelta(days=3)).replace(hour=10, minute=5).isoformat(),))
        self.conn.commit()
        s = self.rollup.day_stats(self.conn.cursor(), self.day)
        self.assertEqual((s["kwh"], s["n_pos"], s["sb_p15_w"]), (1.5, 4, 100.0))

    def test_a_day_that_has_only_imported_rows_has_no_totals(self):
        self.conn.execute("INSERT INTO measurements (ts_utc, total_power_import_kwh, raw_json) VALUES ('2001-01-01T10:00:00+00:00', 1, '{\"source\": \"csv_import\"}')")
        self.assertIsNone(self.rollup.day_stats(self.conn.cursor(), "2001-01-01"))

    def test_a_day_without_positive_power_has_no_standby(self):
        self.conn.execute("UPDATE measurements SET active_power_w = 0")
        s = self.rollup.day_stats(self.conn.cursor(), self.day)
        self.assertEqual((s["n_pos"], s["sb_p15_w"]), (0, None))


class FillMissingTests(unittest.TestCase):
    def setUp(self):
        self.rollup = fresh("rollup")
        self.now = utc_now()
        rows = []
        for ago, base in ((5, 1000.0), (4, 1002.0), (2, 1004.0), (0, 1006.0)):   # nothing three days ago
            rows += day_rows(self.now, ago, base)
        self.path = make_db(rows)
        self.conn = sqlite3.connect(self.path)
        self.addCleanup(self.conn.close)

    def stored(self):
        return [r[0] for r in self.conn.execute("SELECT day_local FROM daily_stats ORDER BY day_local")]

    def test_every_finished_day_with_data_is_written_and_today_is_not(self):
        self.assertEqual(self.rollup.fill_missing(self.conn), 3)
        self.assertEqual(len(self.stored()), 3)
        today = self.conn.execute("SELECT date('now','localtime')").fetchone()[0]
        self.assertNotIn(today, self.stored())

    def test_a_second_run_writes_nothing(self):
        self.rollup.fill_missing(self.conn)
        self.assertEqual(self.rollup.fill_missing(self.conn), 0)

    def test_a_new_day_is_added_after_the_last_row(self):
        self.rollup.fill_missing(self.conn)
        self.conn.executemany("INSERT INTO measurements (ts_utc, total_power_import_kwh, active_power_w, raw_json) VALUES (?,?,?, '{}')",
                              [((self.now - timedelta(days=1)).replace(hour=10, minute=m).isoformat(), 1005.0 + m / 100, 50.0) for m in (0, 10)])
        self.conn.commit()
        self.assertEqual(self.rollup.fill_missing(self.conn), 1)
        self.assertEqual(len(self.stored()), 4)

    def test_a_row_that_is_there_is_not_changed(self):
        self.rollup.fill_missing(self.conn)
        self.conn.execute("UPDATE daily_stats SET kwh = 42")
        self.conn.commit()
        self.rollup.fill_missing(self.conn)
        self.assertEqual({r[0] for r in self.conn.execute("SELECT kwh FROM daily_stats")}, {42.0})

    def test_an_empty_database_writes_nothing(self):
        path = make_db()
        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        self.assertEqual(self.rollup.fill_missing(conn), 0)


class OutageAndSummerTimeTests(unittest.TestCase):
    """A month equals the highest minus the lowest counter, also over a stop and on the days summer time changes."""

    def setUp(self):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "Europe/Stockholm"
        time.tzset()

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

        self.addCleanup(restore)
        self.rollup = fresh("rollup")
        from datetime import datetime, timezone
        rows, kwh = [], 500.0
        start = datetime(2026, 3, 27, 0, 0, tzinfo=timezone.utc)
        for i in range(0, 6 * 24 * 3):          # six days, every 20 minutes
            ts = start + timedelta(minutes=20 * i)
            if datetime(2026, 3, 28, 20, 0, tzinfo=timezone.utc) <= ts < datetime(2026, 3, 29, 7, 0, tzinfo=timezone.utc):
                kwh += 0.02                      # the collector was stopped: the counter still runs
                continue
            kwh += 0.02
            rows.append({"ts": ts, "w": 100.0, "kwh": kwh})
        self.path = make_db(rows)
        self.conn = sqlite3.connect(self.path)
        self.addCleanup(self.conn.close)

    def test_a_day_counts_the_same_rows_as_the_old_expression_when_summer_time_changes(self):
        for day in ("2026-03-28", "2026-03-29", "2026-03-30"):
            old = self.conn.execute("SELECT ROUND(MAX(total_power_import_kwh)-MIN(total_power_import_kwh),3), COUNT(*) FROM measurements WHERE date(ts_utc,'localtime')=?", (day,)).fetchone()
            new = self.rollup.day_stats(self.conn.cursor(), day)
            self.assertEqual((new["kwh"], new["n_pos"]), old, day)

    def test_the_days_and_the_gaps_add_up_to_the_counter_of_the_period(self):
        days = self.rollup.days_with_live(self.conn.cursor())
        total = round(sum(d["kwh"] + d["gap_kwh"] for d in days), 3)
        first, last = self.conn.execute("SELECT MIN(total_power_import_kwh), MAX(total_power_import_kwh) FROM measurements").fetchone()
        self.assertEqual(total, round(last - first, 3))
        self.assertGreater(max(d["gap_kwh"] for d in days), 0.02)    # the stop is in a gap


class OlderTableTests(unittest.TestCase):
    """A daily_stats table that an earlier version made has no kwh_first and kwh_last."""

    OLD = ("CREATE TABLE daily_stats (day_local TEXT PRIMARY KEY, kwh REAL, v1_avg REAL, v2_avg REAL, v3_avg REAL, "
           "a1_max REAL, a2_max REAL, a3_max REAL, updated_at TEXT, n_pos INTEGER, sb_p15_w REAL)")

    def setUp(self):
        self.rollup = fresh("rollup")
        self.collector = fresh("collector")
        self.now = utc_now()
        self.path = make_db(day_rows(self.now, 3, 1000.0) + day_rows(self.now, 2, 1002.0))
        conn = sqlite3.connect(self.path)
        conn.execute("DROP TABLE daily_stats")
        conn.execute(self.OLD)
        day = conn.execute("SELECT date(?, 'localtime')", ((self.now - timedelta(days=3)).replace(hour=10).isoformat(),)).fetchone()[0]
        conn.execute("INSERT INTO daily_stats (day_local, kwh, n_pos, sb_p15_w) VALUES (?, 1.5, 4, 100)", (day,))
        conn.commit()
        conn.close()
        self.day = day

    def test_the_missing_columns_are_added_and_the_old_rows_are_filled(self):
        conn = self.collector.init_db(self.path)
        self.addCleanup(conn.close)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_stats)")}
        self.assertTrue({"kwh_first", "kwh_last"} <= cols)
        row = conn.execute("SELECT kwh, kwh_first, kwh_last FROM daily_stats WHERE day_local = ?", (self.day,)).fetchone()
        self.assertEqual(row, (1.5, 1000.0, 1001.5))

    def test_the_days_after_the_old_rows_are_written_with_the_new_columns(self):
        conn = self.collector.init_db(self.path)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_stats").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_stats WHERE kwh_first IS NULL").fetchone()[0], 0)

    def test_a_row_without_counters_is_counted_from_the_samples_until_it_is_upgraded(self):
        """The window after the columns are added and before the old rows are filled must not count a day twice."""
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        for column in ("kwh_first", "kwh_last"):
            conn.execute(f"ALTER TABLE daily_stats ADD COLUMN {column} REAL")
        conn.commit()
        days = self.rollup.days_with_live(conn.cursor())
        self.assertEqual(round(sum(d["kwh"] + d["gap_kwh"] for d in days), 3), 3.5)   # the counter went from 1000.0 to 1003.5

    def test_a_failed_upgrade_of_the_old_rows_does_not_stop_the_new_days(self):
        conn = self.collector.init_db(self.path)
        self.addCleanup(conn.close)
        conn.execute("DELETE FROM daily_stats WHERE day_local > ?", (self.day,))
        conn.commit()
        with mock.patch.object(self.rollup, "fill_counters", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(self.rollup.fill_missing(conn), 1)

    def test_a_second_start_changes_nothing(self):
        self.collector.init_db(self.path).close()
        conn = self.collector.init_db(self.path)
        self.addCleanup(conn.close)
        self.assertEqual(self.rollup.fill_counters(conn), 0)


class NotNullTests(unittest.TestCase):
    def test_a_day_without_positive_power_is_written_to_an_older_table_that_says_not_null(self):
        rollup, collector = fresh("rollup"), fresh("collector")
        now = utc_now()
        rows = [{**r, "w": 0.0} for r in day_rows(now, 3, 1000.0)]
        path = make_db(rows)
        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        conn.execute("DROP TABLE daily_stats")
        conn.execute("CREATE TABLE daily_stats (day_local TEXT PRIMARY KEY, kwh REAL NOT NULL DEFAULT 0, kwh_first REAL, kwh_last REAL, v1_avg REAL, v2_avg REAL, v3_avg REAL, "
                     "a1_max REAL, a2_max REAL, a3_max REAL, updated_at TEXT NOT NULL DEFAULT '', n_pos INTEGER NOT NULL DEFAULT 0, "
                     "sb_p15_w INTEGER NOT NULL DEFAULT 0)")
        conn.commit()
        self.assertEqual(rollup.fill_missing(conn), 1)
        self.assertEqual(conn.execute("SELECT n_pos, sb_p15_w FROM daily_stats").fetchone(), (0, 0))
        collector.init_db(path).close()


class WeekStandbyTests(unittest.TestCase):
    def test_the_week_gives_the_same_standby_as_the_days_of_the_week(self):
        api = fresh("api_server")
        now = utc_now()
        rows = day_rows(now, 1, 1000.0) + [{**r, "w": r["w"] * 3} for r in day_rows(now, 0, 1002.0)]   # different powers on the two days
        path = make_db(rows)
        with mock.patch.object(api, "DB", path):
            week = api.history("week", {})
            conn = sqlite3.connect(path)
            try:
                days = fresh("rollup").days_with_live(conn.cursor())
            finally:
                conn.close()
        # Only the days of the week count. On a Monday, yesterday belongs to the week before.
        days = [d for d in days if week["start_date"] <= d["day_local"] <= week["end_date"]]
        sb = fresh("rollup").group(days, 0).get("", {})
        self.assertEqual((week["standby_w"], week["standby_kwh"]), (sb.get("standby_w", 0), sb.get("standby_kwh", 0.0)))
        self.assertGreater(len(days), 0)


class GapTests(unittest.TestCase):
    def test_a_day_without_a_counter_does_not_lose_the_use_around_it(self):
        rollup = fresh("rollup")
        days = [{"kwh_first": 10.0, "kwh_last": 11.0}, {"kwh_first": None, "kwh_last": None}, {"kwh_first": 15.0, "kwh_last": 16.0}]
        rollup.add_gaps(days)
        self.assertEqual([d["gap_kwh"] for d in days], [0.0, 0.0, 4.0])

    def test_a_counter_that_goes_down_gives_no_gap(self):
        rollup = fresh("rollup")
        days = [{"kwh_first": 10.0, "kwh_last": 11.0}, {"kwh_first": 2.0, "kwh_last": 3.0}]
        rollup.add_gaps(days)
        self.assertEqual(days[1]["gap_kwh"], 0.0)

    def test_the_use_over_midnight_of_a_month_or_year_boundary_goes_to_the_later_period(self):
        rollup = fresh("rollup")
        days = [
            {"day_local": "2026-11-30", "kwh": 1.0, "kwh_first": 100.0, "kwh_last": 101.0},
            {"day_local": "2026-12-01", "kwh": 2.0, "kwh_first": 103.0, "kwh_last": 105.0},
            {"day_local": "2027-01-01", "kwh": 1.0, "kwh_first": 106.0, "kwh_last": 107.0},
        ]
        rollup.add_gaps(days)
        for d in days:
            d.update({"v1_avg": None, "v2_avg": None, "v3_avg": None, "a1_max": None, "a2_max": None, "a3_max": None, "n_pos": 0, "sb_p15_w": None})
        month = rollup.group(days, 7)
        year = rollup.group(days, 4)
        self.assertEqual((month["2026-11"]["kwh"], month["2026-12"]["kwh"], month["2027-01"]["kwh"]), (1.0, 4.0, 2.0))
        # The year total is the highest minus the lowest counter, for each year with its own first gap.
        self.assertEqual((year["2026"]["kwh"], year["2027"]["kwh"]), (5.0, 2.0))


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.rollup = fresh("rollup")

    def day(self, key, kwh, v, a, n, sb):
        return {"day_local": key, "kwh": kwh, "v1_avg": v, "v2_avg": v, "v3_avg": v, "a1_max": a, "a2_max": a, "a3_max": a, "n_pos": n, "sb_p15_w": sb}

    def test_a_month_adds_energy_averages_voltage_and_takes_the_highest_current(self):
        g = self.rollup.group([self.day("2026-11-01", 2.0, 230.0, 5.0, 10, 100.0), self.day("2026-11-02", 3.0, 234.0, 9.0, 30, 200.0), self.day("2026-12-01", 1.0, 228.0, 2.0, 5, 50.0)], 7)
        self.assertEqual(g["2026-11"]["kwh"], 5.0)
        self.assertEqual((g["2026-11"]["v1"], g["2026-11"]["a1"]), (232.0, 9.0))
        self.assertEqual(g["2026-12"]["kwh"], 1.0)

    def test_standby_power_is_weighted_by_the_samples_of_each_day(self):
        with mock.patch.object(self.rollup, "POLL_INTERVAL_SEC", 10):
            g = self.rollup.group([self.day("2026-11-01", 1, 230, 1, 360, 100.0), self.day("2026-11-02", 1, 230, 1, 1080, 200.0)], 7)["2026-11"]
        self.assertEqual(g["standby_w"], 175)                 # (100*360 + 200*1080) / 1440
        self.assertEqual(g["standby_kwh"], round(0.1 * 1 + 0.2 * 3, 2))

    def test_a_day_without_voltage_or_standby_gives_none_and_zero(self):
        g = self.rollup.group([self.day("2026-11-01", 1.0, None, None, 0, None)], 7)["2026-11"]
        self.assertEqual((g["v1"], g["a1"], g["standby_w"], g["standby_kwh"]), (None, None, 0, 0.0))


class ViewTests(unittest.TestCase):
    """The month and year views give the same answer from daily_stats and from the samples, and the days that
    are not in the table are counted from the samples."""

    def setUp(self):
        self.api = fresh("api_server")
        self.now = utc_now()
        rows = []
        for ago in (40, 12, 11, 2, 1, 0):
            rows += day_rows(self.now, ago, 1000.0 + 2 * (40 - ago))
        self.path = make_db(rows)
        patcher = mock.patch.object(self.api, "DB", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fill(self):
        import collector
        collector.init_db(self.path).close()

    def views(self):
        return {p: self.api.history(p, {}) for p in ("month", "year")}

    def test_the_table_gives_the_same_views_as_the_samples(self):
        before = self.views()
        self.fill()
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM daily_stats").fetchone()[0], 5)
        self.assertEqual(self.views(), before)

    def test_the_views_do_not_read_the_samples_of_a_finished_day_that_is_in_the_table(self):
        self.fill()
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        conn.execute("UPDATE daily_stats SET kwh = 1000 WHERE day_local = (SELECT MAX(day_local) FROM daily_stats)")
        conn.commit()
        total = sum(p["val"] for p in self.api.history("year", {})["points"])
        self.assertGreater(total, 1000)

    def test_a_finished_day_that_is_not_in_the_table_is_counted_from_the_samples(self):
        self.fill()
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        before = self.views()
        conn.execute("DELETE FROM daily_stats WHERE day_local = (SELECT MAX(day_local) FROM daily_stats)")
        conn.commit()
        self.assertEqual(self.views(), before)

    def test_the_total_is_the_highest_minus_the_lowest_counter(self):
        # The days are apart, so the use between them is in the total too.
        points = self.api.history("year", {})["points"]
        self.assertEqual(round(sum(p["val"] for p in points), 3), 81.5)

    def test_the_month_and_year_cards_agree_with_their_views(self):
        self.fill()
        stats = self.api.stats()
        month = self.api.history("month", {})["points"]
        year = self.api.history("year", {})["points"]
        today = self.now.astimezone().date()
        self.assertEqual(stats["month_kwh"], month[today.month - 1]["val"])
        self.assertEqual(stats["year_kwh"], year[-1]["val"])

    def test_no_card_reads_a_month_or_a_year_of_samples(self):
        self.fill()
        spans = []
        real = self.api.m_kwh

        def recording(cur, where_sql, params=()):
            spans.append(params)
            return real(cur, where_sql, params)

        with mock.patch.object(self.api, "m_kwh", recording):
            self.api.stats()
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        for lo, hi in spans:
            days = conn.execute("SELECT julianday(?) - julianday(?)", (hi, lo)).fetchone()[0]
            self.assertLessEqual(days, 7.5, (lo, hi))     # a day or a week at most

    def test_a_day_of_imported_rows_is_not_counted_again_from_the_samples(self):
        self.fill()
        conn = sqlite3.connect(self.path)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO daily_stats (day_local, kwh, n_pos, sb_p15_w, updated_at) VALUES ('2001-01-01', 0.0, 96, 100, 'x')")
        conn.commit()
        with mock.patch.object(self.rollup_module(), "day_stats", wraps=self.rollup_module().day_stats) as counted:
            self.rollup_module().days_with_live(conn.cursor())
        self.assertNotIn("2001-01-01", [c.args[1] for c in counted.call_args_list])

    def rollup_module(self):
        return __import__("rollup")

    def test_a_missing_table_gives_the_same_answer(self):
        before = self.views()
        conn = sqlite3.connect(self.path)
        conn.execute("DROP TABLE daily_stats")
        conn.commit()
        conn.close()
        self.assertEqual(self.views(), before)


if __name__ == "__main__":
    unittest.main()
