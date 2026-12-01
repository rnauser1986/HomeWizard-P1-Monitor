# Languages

The program comes in English (`en`, the default) and Swedish (`sv`). Everything the person sees follows `HW_LANG`:

- the statistics page and the power quality page,
- the names of the days and the months, and the week label (`week 48`),
- the texts of the alarms (the Signal messages and the log line after the tag),
- the label of the currency: `SEK` is `kr` in Swedish (`HW_CURRENCY=EUR` shows `EUR`, and `€` in Swedish).

The tags in the log (`[VOLTAGE_LOW]`, `[POLL_ERR]` and so on), the other log lines and the JSON field names stay English, so a
search in the log works in every language.

## Choose a language

Set the language in `.env` and restart the two services (`systemctl restart homewizard-collector homewizard-api`, or
`docker compose up -d`):

```
HW_LANG=sv
```

If the pack is missing or broken, the program says so in the log (`[CONFIG] ...`) and stays English. It never stops for it.

## Make your own language

A language is one file, `lang/<code>.json`: one JSON object that maps an English text to the text in your language. Use the
two-letter code of the language as the file name (`es.json`, `de.json`).

1. Copy `lang/sv.json` to `lang/es.json`.
2. Translate the **values**. Never change the keys: a key is the exact English text of the program.
3. Keep the `{fields}` of a text, such as `{mins}` or `{limit:.1f}`. They are filled with the numbers of the program. A
   translation with other fields is not used and the English text is shown.
4. Set `HW_LANG=es` and restart.

Rules for a translation:

- Do not use a quote (`'` or `"`), a backtick, a backslash, `${` or `<` in it. The texts sit inside the code of the page, and one of
  these would break the page. The program leaves such a text out and says so in the log (`[CONFIG] ...`). Write a plain
  apostrophe as a typographic one if the language needs it.
- The names of the days and months must be one word, because the page cuts the label at the first space.

Example of three lines in `es.json`:

```json
{
  "Day": "Día",
  "Week": "Semana",
  "week {n}": "semana {n}"
}
```

How the pages are translated: the program replaces each text of the pack in the page, in one pass, the longest text first. A
short text only matches as a whole word, so `Day` is never found inside `getDay`. A text that is not in your pack stays English,
so a pack can start small and grow. To find the English texts of the pages, search `ui.html` and `pq_page.py`. The texts of the
alarms are the first argument of `t(...)` in the `alarm_*.py` files.

Some texts are written in capitals in the page (`NOW`, `WEEK`, `POWER PEAK (`). They are separate keys in the pack.

## Where the packs are

- **Install script** (`install/install.sh`): it copies `en.json` and `sv.json` to `/opt/homewizard/lang/`. Your own pack in that
  folder is not touched when you install again.
- **Docker**: the image holds `lang/` in `/app/lang`. To use your own pack, mount the file, for example in
  `docker-compose.yml`: `- ./lang/es.json:/app/lang/es.json:ro` under `volumes:`, and set `HW_LANG=es` in `.env`.

## What is not translated

- The time axis of the power quality charts uses the Swedish date format (`sv-SE`) and the time zone `Europe/Stockholm` in every
  language (see Known gaps in [ARCHITECTURE.md](ARCHITECTURE.md)).
- The number format. The statistics page already writes a decimal comma on the bars.
- The documents (`README.md`, this folder) are English.
