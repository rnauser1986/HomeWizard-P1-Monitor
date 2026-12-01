import json
import sqlite3
import unittest
from unittest import mock

from tests.helpers import fresh, make_db


def reply(items):
    r = mock.MagicMock()
    r.__enter__.return_value.read.return_value = json.dumps(items).encode()
    return r


class TariffTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = fresh("tariff_mod")
        self.path = make_db()
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)

    def set_config(self, **values):
        base = {"id": 1, "start_date": "2026-11-01", "mode": "fixed", "interval_min": 60, "area": "SE3",
                "fixed_sek": 1.5, "add_sek": 0.0, "vat_pct": 0.0, "currency": "SEK"}
        base.update(values)
        self.conn.execute("INSERT OR REPLACE INTO tariff_config (id, start_date, mode, interval_min, area, fixed_sek, add_sek, vat_pct, currency) VALUES (:id,:start_date,:mode,:interval_min,:area,:fixed_sek,:add_sek,:vat_pct,:currency)", base)
        self.conn.commit()

    def add_spot(self, slot, sek):
        self.conn.execute("INSERT OR REPLACE INTO spot_prices VALUES (?, ?)", (slot, sek))
        self.conn.commit()

    def rate(self, when):
        return self.mod.effective_rate(self.conn.cursor(), self.path, when)


class ApplyTariffTests(TariffTestCase):
    def test_surcharge_then_vat(self):
        self.assertEqual(self.mod.apply_tariff(1.50, {"add_sek": 0.08, "vat_pct": 25.0}), round((1.50 + 0.08) * 1.25, 4))

    def test_missing_values_count_as_zero(self):
        self.assertEqual(self.mod.apply_tariff(1.5, {"add_sek": None, "vat_pct": None}), 1.5)


class DefaultConfigTests(TariffTestCase):
    def test_an_empty_table_gives_the_defaults_from_the_settings(self):
        cfg = self.mod.get_cfg(self.conn.cursor())
        self.assertEqual(cfg["mode"], "fixed")
        self.assertEqual(cfg["fixed_sek"], self.mod.DEFAULT_FIXED_PRICE)
        self.assertEqual(cfg["area"], self.mod.DEFAULT_PRICE_AREA)
        self.assertEqual(cfg["start_date"], self.mod.DEFAULT_TARIFF_START_DATE)


class FixedPriceTests(TariffTestCase):
    def test_fixed_mode_uses_the_fixed_price(self):
        self.set_config(mode="fixed", fixed_sek=2.0, vat_pct=25.0)
        self.assertEqual(self.rate("2026-12-01 12:00"), 2.5)

    def test_before_the_start_date_the_price_is_fixed_even_in_dynamic_mode(self):
        self.set_config(mode="dynamic", fixed_sek=1.0)
        self.add_spot("2026-10-15 12:00", 9.0)
        self.assertEqual(self.rate("2026-10-15 12:30"), 1.0)


class DynamicPriceTests(TariffTestCase):
    def setUp(self):
        super().setUp()
        self.set_config(mode="dynamic", fixed_sek=1.0)
        patcher = mock.patch.object(self.mod, "sync_spots")
        self.sync = patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_price_of_the_hour_is_used(self):
        self.add_spot("2026-11-24 12:00", 0.80)
        self.assertEqual(self.rate("2026-11-24 12:59"), 0.80)
        self.sync.assert_not_called()

    def test_quarter_hour_slots_when_the_interval_is_15(self):
        self.set_config(mode="dynamic", interval_min=15, fixed_sek=1.0)
        self.add_spot("2026-11-24 12:00", 0.80)
        self.add_spot("2026-11-24 12:15", 0.95)
        self.assertEqual(self.rate("2026-11-24 12:29"), 0.95)

    def test_a_missing_price_triggers_a_sync_and_then_the_fixed_price(self):
        self.assertEqual(self.rate("2026-11-24 12:00"), 1.0)
        self.sync.assert_called_once()

    def test_a_price_that_the_sync_brings_is_used(self):
        self.sync.side_effect = lambda *a, **k: self.add_spot("2026-11-24 12:00", 0.55)
        self.assertEqual(self.rate("2026-11-24 12:10"), 0.55)

    def test_a_price_older_than_the_limit_is_not_used(self):
        self.add_spot("2026-11-22 20:00", 9.0)           # 40 hours before the slot
        self.assertEqual(self.rate("2026-11-24 12:00"), 1.0)
        self.sync.assert_called_once()

    def test_a_price_just_inside_the_limit_is_used(self):
        self.add_spot("2026-11-23 00:00", 0.70)          # exactly 36 hours before
        self.assertEqual(self.rate("2026-11-24 12:00"), 0.70)

    def test_surcharge_and_vat_apply_to_the_spot_price(self):
        self.set_config(mode="dynamic", add_sek=0.10, vat_pct=25.0)
        self.add_spot("2026-11-24 12:00", 0.50)
        self.assertEqual(self.rate("2026-11-24 12:00"), round((0.50 + 0.10) * 1.25, 4))


class SyncTests(TariffTestCase):
    def test_the_price_service_is_called_at_most_once_in_the_cooldown(self):
        clock = [1000.0]
        with mock.patch.object(self.mod, "fetch_day_spots") as fetch, \
             mock.patch.object(self.mod.time, "time", lambda: clock[0]):
            self.mod.sync_spots(self.path, "SE3")
            self.assertEqual(fetch.call_count, 2)           # today and tomorrow
            self.mod.sync_spots(self.path, "SE3")
            self.assertEqual(fetch.call_count, 2)
            clock[0] += self.mod.SYNC_COOLDOWN_SEC
            self.mod.sync_spots(self.path, "SE3")
            self.assertEqual(fetch.call_count, 4)

    def test_a_forced_sync_ignores_the_cooldown(self):
        with mock.patch.object(self.mod, "fetch_day_spots") as fetch:
            self.mod.sync_spots(self.path, "SE3")
            self.mod.sync_spots(self.path, "SE3", force=True)
            self.assertEqual(fetch.call_count, 4)


class FetchTests(TariffTestCase):
    def stored(self):
        return dict(sqlite3.connect(self.path).execute("SELECT slot_key, sek_per_kwh FROM spot_prices").fetchall())

    def test_prices_are_stored_by_slot(self):
        items = [{"time_start": "2026-11-24T12:00:00+01:00", "SEK_per_kWh": 0.5},
                 {"time_start": "2026-11-24T13:00:00+01:00", "SEK_per_kWh": "0.75"}]
        with mock.patch("urllib.request.urlopen", return_value=reply(items)) as urlopen:
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        request = urlopen.call_args.args[0]
        self.assertIn("2026/11-24_SE3.json", request.full_url)
        # The service answers 403 to the default Python name.
        self.assertEqual(request.get_header("User-agent"), "HomeWizard-P1-Monitor")
        self.assertEqual(self.stored(), {"2026-11-24 12:00": 0.5, "2026-11-24 13:00": 0.75})

    def test_bad_items_are_skipped(self):
        items = [{"time_start": "2026-11-24T12:00:00+01:00", "SEK_per_kWh": "abc"},
                 {"time_start": "2026-11-24T13:00:00+01:00"},
                 {"SEK_per_kWh": 1.0},
                 {"time_start": "2026-11-24T14:00:00+01:00", "SEK_per_kWh": 2.0}]
        with mock.patch("urllib.request.urlopen", return_value=reply(items)):
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        self.assertEqual(self.stored(), {"2026-11-24 14:00": 2.0})

    def test_an_answer_that_is_not_a_list_changes_nothing(self):
        with mock.patch("urllib.request.urlopen", return_value=reply({"error": "x"})):
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        self.assertEqual(self.stored(), {})

    def test_a_failing_service_never_raises(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        self.assertEqual(self.stored(), {})

    def test_a_failed_fetch_is_logged(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")), \
                mock.patch("builtins.print") as printed:
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        line = printed.call_args.args[0]
        self.assertIn("[SPOT_ERR] 2026-11-24 SE3: OSError", line)

    def test_an_answer_that_is_not_a_list_is_logged(self):
        with mock.patch("urllib.request.urlopen", return_value=reply({"error": "x"})), \
                mock.patch("builtins.print") as printed:
            self.mod.fetch_day_spots(self.path, "SE3", "2026-11-24")
        self.assertIn("[SPOT_ERR]", printed.call_args.args[0])


class EuroTests(unittest.TestCase):
    """HW_CURRENCY=EUR: its own spot table, the euro field of the service, and a tariff row in kronor is not used."""

    def setUp(self):
        import config
        import tariff_mod
        # The cleanups run last in, first out: the environment goes back first, then the modules are read again.
        self.addCleanup(lambda: (fresh("config"), fresh("tariff_mod")))
        patcher = mock.patch.dict("os.environ", {"HW_CURRENCY": "EUR"})
        patcher.start()
        self.addCleanup(patcher.stop)
        fresh("config")
        self.config = config
        self.mod = fresh("tariff_mod")
        del tariff_mod
        self.path = make_db()
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)

    def test_the_fixed_price_defaults_to_a_euro_price(self):
        self.assertEqual(self.config.CURRENCY, "EUR")
        self.assertEqual(self.config.DEFAULT_FIXED_PRICE, 0.15)
        self.assertEqual(self.mod.effective_rate(self.conn.cursor(), self.path, "2026-12-01 10:00"), round(0.15 * 1.25, 4))

    def test_the_old_name_of_the_price_still_works(self):
        with mock.patch.dict("os.environ", {"HW_DEFAULT_FIXED_SEK": "2.5"}):
            self.assertEqual(fresh("config").DEFAULT_FIXED_PRICE, 2.5)
        with mock.patch.dict("os.environ", {"HW_DEFAULT_FIXED_SEK": "2.5", "HW_DEFAULT_FIXED_PRICE": "0.2"}):
            self.assertEqual(fresh("config").DEFAULT_FIXED_PRICE, 0.2)

    def test_a_bad_currency_is_sek_and_the_log_says_so(self):
        with mock.patch.dict("os.environ", {"HW_CURRENCY": "usd"}):
            config = fresh("config")
            self.assertEqual(config.CURRENCY, "SEK")
            self.assertIn("'USD'", config.CURRENCY_PROBLEM)

    def test_the_spot_prices_come_in_euro_and_go_to_their_own_table(self):
        items = [{"time_start": "2026-12-01T12:00:00+01:00", "SEK_per_kWh": 9.0, "EUR_per_kWh": 0.8}]
        with mock.patch.object(self.mod.urllib.request, "urlopen", return_value=reply(items)):
            self.mod.fetch_day_spots(self.path, "SE3", "2026-12-01")
        self.assertEqual(dict(self.conn.execute("SELECT slot_key, eur_per_kwh FROM spot_prices_eur").fetchall()), {"2026-12-01 12:00": 0.8})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM spot_prices").fetchone()[0], 0)

    def test_the_dynamic_price_reads_the_euro_table(self):
        self.conn.execute("INSERT INTO tariff_config (id, start_date, mode, interval_min, area, fixed_sek, add_sek, vat_pct, currency) "
                          "VALUES (1, '2026-11-01', 'dynamic', 60, 'SE3', 0.15, 0.0, 0.0, 'EUR')")
        self.conn.execute("INSERT INTO spot_prices_eur VALUES ('2026-12-01 12:00', 0.8)")
        self.conn.commit()
        self.assertEqual(self.mod.effective_rate(self.conn.cursor(), self.path, "2026-12-01 12:30"), 0.8)

    def test_a_row_in_kronor_is_not_used_for_the_prices(self):
        self.conn.execute("INSERT INTO tariff_config (id, start_date, mode, interval_min, area, fixed_sek, add_sek, vat_pct) "
                          "VALUES (1, '2026-11-01', 'fixed', 60, 'SE3', 1.5, 0.08, 0.0)")
        self.conn.commit()
        with mock.patch("builtins.print") as out:
            rate = self.mod.effective_rate(self.conn.cursor(), self.path, "2026-12-01 12:30")
            self.mod.effective_rate(self.conn.cursor(), self.path, "2026-12-01 12:30")
        self.assertEqual(rate, 0.15)
        self.assertEqual(out.call_count, 1)
        self.assertIn("[CONFIG]", out.call_args[0][0])

    def test_kronor_keep_the_table_and_the_field_of_the_first_version(self):
        self.assertEqual(self.mod.SPOT_TABLE, "spot_prices_eur")
        with mock.patch.dict("os.environ", {"HW_CURRENCY": "SEK"}):
            fresh("config")
            mod = fresh("tariff_mod")
            self.assertEqual(mod.SPOT_TABLE, "spot_prices")
            self.assertEqual(mod.SPOT_FIELD, "SEK_per_kWh")


if __name__ == "__main__":
    unittest.main()
