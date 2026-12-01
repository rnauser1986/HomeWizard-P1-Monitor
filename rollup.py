"""Daily totals. One row in daily_stats for each finished local day, so the month and year views do not read every sample."""
import sqlite3
from datetime import date, timedelta

from config import POLL_INTERVAL_SEC

# Rows that came from a CSV import hold no meter counter that can be trusted, so the day totals leave them out.
NOT_IMPORT = "(raw_json IS NULL OR raw_json NOT LIKE '%source%csv_import%')"
RANGE = "ts_utc >= ? AND ts_utc < ?"
COLUMNS = ("kwh", "kwh_first", "kwh_last", "v1_avg", "v2_avg", "v3_avg", "a1_max", "a2_max", "a3_max", "n_pos", "sb_p15_w")


def day_bounds(cur, start_date, length):
    """Return (lo, hi): the UTC text bounds [lo, hi) of a local period, in the format of ts_utc.

    start_date is a local date 'YYYY-MM-DD'. length is a SQLite modifier: '+1 day', '+7 days', '+1 month' or '+1 year'.
    """
    row = cur.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%S', ?, 'utc') lo, strftime('%Y-%m-%dT%H:%M:%S', ?, ?, 'utc') hi",
        (start_date, start_date, length),
    ).fetchone()
    return row[0], row[1]


def day_stats(cur, day):
    """The totals of one local day 'YYYY-MM-DD' as a dict with the keys in COLUMNS. None when the day has no rows."""
    bounds = day_bounds(cur, day, "+1 day")
    row = cur.execute(
        "SELECT COUNT(*), ROUND(MAX(total_power_import_kwh)-MIN(total_power_import_kwh),3), MIN(total_power_import_kwh), MAX(total_power_import_kwh),"
        "ROUND(AVG(active_voltage_l1_v),1), ROUND(AVG(active_voltage_l2_v),1), ROUND(AVG(active_voltage_l3_v),1),"
        "ROUND(MAX(active_current_l1_a),2), ROUND(MAX(active_current_l2_a),2), ROUND(MAX(active_current_l3_a),2) "
        "FROM measurements WHERE " + RANGE + " AND " + NOT_IMPORT,
        bounds,
    ).fetchone()
    if not row[0]:
        return None
    out = dict(zip(COLUMNS[:9], (float(row[1] or 0.0),) + tuple(row[2:]), strict=True))
    # The standby power is the 15th percentile of the positive power values, as in the period views.
    base = " FROM measurements WHERE active_power_w > 0 AND " + RANGE + " AND " + NOT_IMPORT
    n = cur.execute("SELECT COUNT(*)" + base, bounds).fetchone()[0]
    out["n_pos"] = n
    out["sb_p15_w"] = None
    if n:
        idx = min(n - 1, int(n * 0.15))
        out["sb_p15_w"] = float(cur.execute(
            "SELECT active_power_w" + base + " ORDER BY active_power_w ASC LIMIT 1 OFFSET ?", bounds + (idx,)).fetchone()[0])
    return out


def read_days(cur, first=None, last=None):
    """The rows of daily_stats between two local dates, both included, as a list of dicts. A missing table gives []."""
    where, params = "", []
    if first:
        where += " AND day_local >= ?"
        params.append(first)
    if last:
        where += " AND day_local <= ?"
        params.append(last)
    try:
        rows = cur.execute("SELECT day_local, " + ", ".join(COLUMNS) + " FROM daily_stats WHERE 1=1" + where + " ORDER BY day_local", params).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(zip(("day_local",) + COLUMNS, tuple(r), strict=True)) for r in rows]


def days_with_live(cur):
    """All days with totals: the rows of daily_stats, plus the days after the last row up to today, counted from the samples.

    Normally the collector has filled every finished day, so only today is counted. If it has not (it was stopped, or the
    table is new), the views still give the right answer, only slower."""
    days = read_days(cur)
    for i, d in enumerate(days):
        if (d["kwh_first"] is None or d["kwh_last"] is None) and (d["kwh"] or 0) > 0:
            # A row from an earlier version that is not upgraded yet has no counters. Count that day from the samples.
            # A row with no energy (a day of imported rows) stays as it is: there is nothing to count again.
            stats = day_stats(cur, d["day_local"])
            if stats:
                stats["day_local"] = d["day_local"]
                days[i] = stats
    today = cur.execute("SELECT date('now','localtime')").fetchone()[0]
    day = date.fromisoformat(days[-1]["day_local"]) + timedelta(days=1) if days else None
    if day is None:
        first = cur.execute("SELECT date(MIN(ts_utc),'localtime') FROM measurements").fetchone()[0]
        day = date.fromisoformat(first) if first else None
    end = date.fromisoformat(today)
    while day is not None and day <= end:
        stats = day_stats(cur, day.isoformat())
        if stats:
            stats["day_local"] = day.isoformat()
            days.append(stats)
        day += timedelta(days=1)
    add_gaps(days)
    return days


def add_gaps(days):
    """Give each day the energy used between the last counter of the day before and its own first counter ("gap_kwh").

    A day counts its own highest minus lowest counter, so the use over midnight, or over a stop of the collector, would be lost
    without this. The gap goes to the later day, so a month holds the use up to its first sample too."""
    last = None   # the last counter seen. A day without a counter does not reset it.
    for d in days:
        gap = 0.0
        if last is not None and d["kwh_first"] is not None:
            gap = max(0.0, round(d["kwh_first"] - last, 3))
        d["gap_kwh"] = gap
        if d["kwh_last"] is not None:
            last = d["kwh_last"]


def fill_counters(c):
    """Write kwh_first and kwh_last for the days in daily_stats that have none (rows from an earlier version).
    Return the number of days changed."""
    cur = c.cursor()
    days = [row[0] for row in cur.execute("SELECT day_local FROM daily_stats WHERE kwh_first IS NULL OR kwh_last IS NULL")]
    changed = 0
    for day in days:
        stats = day_stats(cur, day)
        if stats and stats["kwh_first"] is not None:
            cur.execute("UPDATE daily_stats SET kwh_first = ?, kwh_last = ? WHERE day_local = ?", (stats["kwh_first"], stats["kwh_last"], day))
            changed += 1
            c.commit()
    return changed


def fill_missing(c):
    """Write a row for each finished day after the last row, up to yesterday. Return the number of days written.

    The first run on an old database writes every day of the history. The next runs write one day."""
    try:
        fill_counters(c)
    except sqlite3.Error:
        c.rollback()   # the new days are still written, and the old rows are tried again at the next call
    cur = c.cursor()
    last = cur.execute("SELECT MAX(day_local) FROM daily_stats").fetchone()[0]
    if last:
        day = date.fromisoformat(last) + timedelta(days=1)
    else:
        first = cur.execute("SELECT date(MIN(ts_utc),'localtime') FROM measurements").fetchone()[0]
        if not first:
            return 0
        day = date.fromisoformat(first)
    today = date.fromisoformat(cur.execute("SELECT date('now','localtime')").fetchone()[0])
    written = 0
    while day < today:
        stats = day_stats(cur, day.isoformat())
        if stats:
            cur.execute(
                "INSERT OR IGNORE INTO daily_stats (day_local, " + ", ".join(COLUMNS) + ", updated_at) VALUES (?,"
                + ",".join("?" * len(COLUMNS)) + ", datetime('now'))",
                (day.isoformat(),) + tuple(0 if (k == "sb_p15_w" and stats[k] is None) else stats[k] for k in COLUMNS),   # 0, not NULL: an older table says NOT NULL
            )
            written += 1
            c.commit()   # one day at a time, so a failure keeps the days that are done
        day += timedelta(days=1)
    return written


def group(days, width):
    """Group day dicts by the first `width` characters of day_local (7: month, 4: year).

    Returns {key: {kwh, v1..v3 (average of the daily averages), a1..a3 (largest daily maximum), standby_w, standby_kwh}}."""
    groups = {}
    for d in days:
        groups.setdefault(d["day_local"][:width], []).append(d)
    out = {}
    for key, items in groups.items():
        item = {"kwh": round(sum((d["kwh"] or 0.0) + d.get("gap_kwh", 0.0) for d in items), 3)}
        for i in (1, 2, 3):
            vs = [d["v%d_avg" % i] for d in items if d["v%d_avg" % i] is not None]
            amps = [d["a%d_max" % i] for d in items if d["a%d_max" % i] is not None]
            item["v%d" % i] = round(sum(vs) / len(vs), 1) if vs else None
            item["a%d" % i] = max(amps) if amps else None
        weight = sum(d["n_pos"] or 0 for d in items if d["sb_p15_w"] is not None)
        if weight:
            item["standby_w"] = int(round(sum(d["sb_p15_w"] * d["n_pos"] for d in items if d["sb_p15_w"] is not None) / weight))
            item["standby_kwh"] = round(sum(d["sb_p15_w"] / 1000.0 * d["n_pos"] * POLL_INTERVAL_SEC / 3600.0 for d in items if d["sb_p15_w"] is not None), 2)
        else:
            item["standby_w"], item["standby_kwh"] = 0, 0.0
        out[key] = item
    return out
