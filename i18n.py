"""Languages. The program is written in English. A language pack is a file lang/<code>.json that maps an English text to the
text in the other language. HW_LANG chooses the pack. No pack, or a text that is not in the pack, stays English."""
import json
import os
import re

from config import BASE_DIR, CURRENCY, CURRENCY_PROBLEM, LANGUAGE

LANG_DIR = os.path.join(str(BASE_DIR), "lang")
_CODE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")


def load_pack(code, lang_dir=LANG_DIR):
    """Read lang/<code>.json. Return (pack, problem). The pack is {} for English and for a pack that cannot be used,
    and the problem is a line for the log (None when there is none)."""
    if code == "en":
        return {}, None
    if not _CODE.match(code):
        return {}, f"HW_LANG={code!r} is not a language code, the pages stay English"
    path = os.path.join(lang_dir, code + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            pack = json.load(f)
        if not isinstance(pack, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in pack.items()):
            raise ValueError("it must be one object of text to text")
    except FileNotFoundError:
        return {}, f"there is no language pack {path}, the pages stay English"
    except (OSError, ValueError) as exc:
        return {}, f"the language pack {path} cannot be used ({exc}), the pages stay English"
    bad = [k for k, v in pack.items() if _breaks_page(k, v)]
    for k in bad:
        del pack[k]
    if bad:
        return pack, f"{len(bad)} texts of {path} are left out because they hold a quote, a backslash, ${{ or < that would break the page, for example {bad[0]!r}"
    return pack, None


def _breaks_page(key, value):
    """A text goes into the code of a page, often inside a JavaScript string. A quote, a backslash, a backtick or ${ in it
    would break the page, and < could close a script. A key that holds the character itself may have it in its value."""
    if not key:
        return True
    return any(ch in value and ch not in key for ch in ("'", '"', "`", "\\", "${", "<"))


PACK, PROBLEM = load_pack(LANGUAGE)
PROBLEM = "; ".join(p for p in (PROBLEM, CURRENCY_PROBLEM) if p) or None
# The pages are written with SEK. With HW_CURRENCY=EUR every whole word SEK becomes EUR before the language pack is used.
_SEK = re.compile(r"(?<!\w)SEK(?!\w)")


def t(text, pack=None, **values):
    """The text in the chosen language. {name} fields in the text are filled from values. A broken translation
    (a field that is not in values) gives the English text, so a typo in a pack never stops the program."""
    translated = (PACK if pack is None else pack).get(text, text)
    if not values:
        return translated
    try:
        return translated.format(**values)
    except (KeyError, IndexError, ValueError):
        return text.format(**values)


def compile_pack(pack):
    """One pattern for all the texts of a pack, the longest first. A text that starts or ends with a letter or a digit
    only matches as a whole word, so 'Day' is not found in 'getDay'."""
    keys = sorted((k for k in pack if k), key=len, reverse=True)
    if not keys:
        return None
    parts = []
    for k in keys:
        head = r"(?<!\w)" if re.match(r"\w", k[0]) else ""
        tail = r"(?!\w)" if re.match(r"\w", k[-1]) else ""
        parts.append(head + re.escape(k) + tail)
    return re.compile("|".join(parts))


_COMPILED = compile_pack(PACK)
_PAGES = {}


def translate_page(html, pack=None, compiled=None):
    """Translate a page: every text of the pack that is in the page is replaced, in one pass. The page is made
    for English, so a page and a pack that do not match leave English text, never a broken page."""
    source = html
    if pack is None:
        pack, compiled = PACK, _COMPILED
        if not pack and CURRENCY == "SEK":
            return html
        cached = _PAGES.get(html)
        if cached is not None:
            return cached
        if CURRENCY != "SEK":
            html = _SEK.sub(CURRENCY, html)
    elif compiled is None:
        compiled = compile_pack(pack)
    out = html if compiled is None else compiled.sub(lambda m: pack[m.group(0)], html)
    if pack is PACK:
        if len(_PAGES) > 16:
            _PAGES.clear()
        _PAGES[source] = out
    return out
