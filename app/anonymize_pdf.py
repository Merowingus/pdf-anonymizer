#!/usr/bin/env python3
"""
anonymize_pdf.py - replace patient data (PHI) in text-based PDFs with obviously fake demo data.

Runs 100% locally. Nothing is sent anywhere.

How it works (short version):
  1. Pass 1 - DETECT: read every text character with its position, rebuild visual lines,
     find labeled fields ("DOB: 01/02/1980"), table columns whose header is a known label
     ("Patient Name | DOB | Phone"), and patterns that are PHI anywhere (phone, SSN, email,
     street addresses, "City, ST 12345").
  2. Build a consistent mapping real value -> fake value (same input -> same fake output).
  3. Pass 2 - REPLACE: every occurrence of every detected value (and every part of every
     detected person name) is removed with a real PDF redaction (the original text is
     deleted from the file, not just covered) and the fake value is written in its place.
  4. Clean metadata, annotations, form fields, bookmarks, attachments.
  5. LEAK CHECK: re-open the output, extract its text and confirm none of the real values
     are still in it. The result is printed per category WITHOUT printing real values.

IMPORTANT: automatic detection is never 100%. A person must review every output file
before it is shared.

Usage:  python anonymize_pdf.py INPUT [INPUT ...] -o OUTPUT_DIR [options]
        python anonymize_pdf.py --help
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import pymupdf  # PyMuPDF >= 1.24
except ImportError:  # older PyMuPDF versions only expose "fitz"
    try:
        import fitz as pymupdf  # type: ignore
    except ImportError:
        sys.exit("PyMuPDF is not installed. Run:  pip install pymupdf")

HERE = Path(__file__).resolve().parent

# PyMuPDF 2.x shifts the remaining text on a line after a redaction (tested with 2.0-2.2),
# which makes the fake text overlap its neighbours. 1.24 - 1.28 keep positions correctly.
_ver = tuple(int(x) for x in re.findall(r"\d+", pymupdf.VersionBind)[:2])
if _ver >= (2, 0):
    print(f"WARNING: PyMuPDF {pymupdf.VersionBind} is installed. Layout may break after replacement. "
          f'Recommended:  pip install "pymupdf>=1.24,<2"', file=sys.stderr)

# --------------------------------------------------------------------------------------
# Patterns
# --------------------------------------------------------------------------------------
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
DATE_RE = re.compile(
    r"(?<![\d/.-])(?:"
    r"\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})"          # 01/02/1980, 1-2-80, 01.02.1980
    r"|\d{4}-\d{1,2}-\d{1,2}"                            # 1980-01-02
    rf"|(?:{MONTHS})[a-z]*\.?\s+\d{{1,2}},?\s+\d{{4}}"   # Jan 2, 1980 / January 2 1980
    rf"|\d{{1,2}}\s+(?:{MONTHS})[a-z]*\.?,?\s+\d{{4}}"   # 2 Jan 1980
    r")(?![\d/])",
    re.IGNORECASE,
)
PHONE_RE = re.compile(
    r"(?<![\w-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?:\s?(?:x|ext\.?)\s?\d{1,5})?(?![\w-])"
)
SSN_RE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
STREET_SUFFIX = (
    r"Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Place|Pl|"
    r"Terrace|Ter|Circle|Cir|Parkway|Pkwy|Highway|Hwy|Trail|Trl|Square|Sq|"
    r"Trace|Trce|Point|Pt|Run|Pass|Path|Cove|Cv|Crossing|Xing|Loop|Alley|Row|Walk|Bend|Ridge|Rdg|Park|Heights|Hts"
)
STREET_SUFFIX = STREET_SUFFIX + "|" + STREET_SUFFIX.upper()
STREET_RE = re.compile(
    r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z0-9][A-Za-z0-9'.-]*\s+){0,4}"
    rf"(?:{STREET_SUFFIX})\b\.?"
    r"(?:,?\s+(?:Apt|Apartment|Suite|Ste|Unit|#)\.?\s*#?\w+)?"
)
CITY_STATE_ZIP_RE = re.compile(
    r"\b([A-Z][A-Za-z.'-]+(?:\s[A-Z][A-Za-z.'-]+){0,2}),\s*([A-Z]{2})(?:,?\s*(?:USA|US))?\s+(\d{5}(?:-\d{4})?)\b"
)
STATE_RE = re.compile(r"\b([A-Z]{2})\b")
NAME_TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "mx"}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "md", "do", "np", "rn", "pa", "pa-c", "fnp", "fnp-c",
                 "aprn", "dnp", "phd", "lpn", "cna", "dds", "pharmd", "mph", "msn", "bsn"}

GENERATORS = {"first_names", "last_names", "streets", "cities", "facilities"}

REGEX_CATEGORIES = {
    "phone": ("phone", PHONE_RE),
    "email": ("email", EMAIL_RE),
    "ssn": ("ssn", SSN_RE),
    "street_address": ("address", STREET_RE),
    "city_state_zip": ("city_state_zip", CITY_STATE_ZIP_RE),
}


# --------------------------------------------------------------------------------------
# Fake value generator with consistent mapping
# --------------------------------------------------------------------------------------
class Faker:
    """Generates obviously fake values. The same real value always gets the same fake."""

    def __init__(self, pools: dict, seed: int | None, mapping: dict | None = None):
        self.p = pools
        self.rng = random.Random(seed)
        self.map: dict[str, dict[str, str]] = mapping or {}
        self.counters: dict[str, int] = {}
        self.used: dict[str, set] = {}
        for cat, m in self.map.items():
            self.used.setdefault(cat, set()).update(m.values())
            self.counters[cat] = len(m)

    # ---- helpers --------------------------------------------------------------------
    def _next(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def _pick(self, pool_name: str, used_key: str, like: str | None = None) -> str:
        """Pick an unused pool value. If `like` is given, prefer values of similar length,
        so the fake text fits into the space of the original text."""
        pool = self.p.get(pool_name, [])
        used = self.used.setdefault(used_key, set())
        mode = self.p.get("source", "mix")          # pools | random | mix
        free = [x for x in pool if x not in used] if mode in ("pools", "mix") else []
        if mode in ("random", "mix") and pool_name in GENERATORS:
            # randomizer: freshly generated candidates, so there is (almost) no limit of values
            free += [x for x in (self._generate(pool_name) for _ in range(12 if mode == "random" else 4))
                     if x not in used]
        if free and like:
            best = min(abs(len(x) - len(like)) for x in free)
            free = [x for x in free if abs(len(x) - len(like)) <= best + 1]
        if free:
            val = self.rng.choice(free)
        else:  # pool exhausted -> add a number to keep values unique
            val = f"{self.rng.choice(pool or ['Demo'])}{self._next(used_key + '_overflow')}"
        used.add(val)
        return val

    def _generate(self, pool_name: str) -> str:
        """Random value built from the 'randomizer' parts in fake_data.json."""
        g = self.p.get("randomizer", {})
        c = self.rng.choice
        if pool_name == "first_names":
            return c(g["first_name_starts"]) + c(g["first_name_ends"])
        if pool_name == "last_names":
            return c(g["last_name_starts"]) + c(g["last_name_ends"])
        if pool_name == "streets":
            return f"{c(g['last_name_starts'])}{c(g['place_ends'])} {c(g['street_types'])}"
        if pool_name == "cities":
            return c(g["last_name_starts"]) + c(g["place_ends"])
        if pool_name == "facilities":
            return f"{c(g['last_name_starts'])}{c(g['place_ends'])} {c(g['facility_types'])}"
        raise KeyError(pool_name)

    def _template(self, template: str, key: str) -> str:
        """'#' -> random digit, '%' -> random digit 2-9. Values are unique within a run."""
        used = self.used.setdefault("tmpl_" + key, set())
        for _ in range(50):
            val = "".join(str(self.rng.randint(0, 9)) if ch == "#" else
                          str(self.rng.randint(2, 9)) if ch == "%" else ch for ch in template)
            if val not in used:
                break
        used.add(val)
        return val

    def remember(self, cat: str, real: str, fake: str) -> str:
        self.map.setdefault(cat, {})[real] = fake
        return fake

    def known(self, cat: str, real: str) -> str | None:
        return self.map.get(cat, {}).get(real)

    # ---- names ----------------------------------------------------------------------
    def name_token(self, token: str, role: str) -> str:
        """role: 'first' or 'last'. Mapping is by lower-cased token, output keeps the case style."""
        key = token.lower()
        fake = self.known("name_token", key)
        if fake is None:
            if self.p.get("name_style") == "numbered":
                fake = f"{'First' if role == 'first' else 'Last'}{self._next('name_' + role):04d}"
            else:
                fake = self._pick("first_names" if role == "first" else "last_names", "name_" + role, token)
            self.remember("name_token", key, fake)
        return match_case(token, fake)

    def person_name(self, real: str) -> str:
        """Fake a full name and keep its layout: 'SMITH, John A.' -> 'PUMPKIN, Cinderella R.'."""
        parts = re.split(r"(\s+|,\s*)", real)

        def is_core(p):
            bare = p.strip(".").lower()
            return (p and not re.fullmatch(r"\s+|,\s*", p) and bare not in NAME_TITLES
                    and bare not in NAME_SUFFIXES and not re.fullmatch(r"[A-Za-z]\.?", p))

        core = [p for p in parts if is_core(p)]
        # "Smith, John" -> comma after the first core word means "Last, First"
        before_comma = real.split(",")[0]
        comma_first = "," in real and len([p for p in re.split(r"\s+", before_comma) if is_core(p)]) == 1 \
            and any(is_core(p) for p in re.split(r"[\s,]+", real.split(",", 1)[1]))
        out, k = [], 0
        for p in parts:
            if not is_core(p):
                if p and re.fullmatch(r"[A-Za-z]\.?", p):  # middle initial
                    out.append(self.rng.choice("ABCDEFGHJKLMNPRSTW") + ("." if p.endswith(".") else ""))
                else:
                    out.append(p)
                continue
            if comma_first:
                role = "last" if k == 0 else "first"
            else:
                role = "last" if (k == len(core) - 1 and len(core) > 1) else "first"
            out.append(self.name_token(p, role))
            k += 1
        return "".join(out)

    # ---- other categories -----------------------------------------------------------
    def phone(self, real: str) -> str:
        digits = re.sub(r"\D", "", real.split("x")[0].split("ext")[0])
        tmpl_digits = re.sub(r"\D", "", self._template(self.p["phone_template"], "phone"))
        if len(digits) == 11:
            tmpl_digits = "1" + tmpl_digits
        return fill_digits(real, tmpl_digits)

    def ssn(self, real: str) -> str:
        return fill_digits(real, re.sub(r"\D", "", self._template(self.p["ssn_template"], "ssn")))

    def zip(self, real: str) -> str:
        z = self._template(self.p["zip_template"], "zip")
        return z + ("-" + str(self.rng.randint(1000, 9999)) if "-" in real else "")

    def identifier(self, real: str) -> str:
        """Random value with the same format: digits -> random digits, letters -> random letters,
        dashes/spaces kept. Leading zeros are kept (MRNs like 00483921 stay 00xxxxxx)."""
        used = self.used.setdefault("identifier", set())
        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        for _ in range(50):
            out, leading = [], True
            for ch in real:
                if ch.isdigit():
                    keep_zero = leading and ch == "0" and len(real) > 4
                    out.append("0" if keep_zero else str(self.rng.randint(0, 9)))
                    leading = leading and keep_zero
                elif ch.isalpha():
                    l = self.rng.choice(letters)
                    out.append(l if ch.isupper() else l.lower()); leading = False
                else:
                    out.append(ch)
            val = "".join(out)
            if val != real and val not in used:
                break
        used.add(val)
        return val

    def email(self, real: str) -> str:
        first = self._pick("first_names", "email_first") if self.p.get("name_style") != "numbered" else "first"
        last = self._pick("last_names", "email_last") if self.p.get("name_style") != "numbered" else "last"
        n = self.rng.randint(1, 99)
        return f"{first}.{last}{n}@{self.rng.choice(self.p['email_domains'])}".lower().replace(" ", "")

    def street(self, real: str) -> str:
        num = str(self.rng.randint(1, 999))
        street = self._pick("streets", "streets", re.sub(r"^\d+\s+|,.*$", "", real))
        apt = re.search(r"(?:Apt|Apartment|Suite|Ste|Unit|#)\.?\s*#?\w+\s*$", real, re.I)
        return f"{num} {street}" + (f", Apt {self.rng.randint(1, 99)}" if apt else "")

    def city(self, real: str) -> str:
        return match_case(real, self._pick("cities", "cities", real))

    def city_state_zip(self, real: str) -> str:
        m = CITY_STATE_ZIP_RE.search(real)
        state = m.group(2) if (m and self.p.get("keep_state_codes", True)) else "ZZ"
        zip_real = m.group(3) if m else "00000"
        return f"{self._pick('cities', 'cities', m.group(1) if m else None)}, {state} {self.zip(zip_real)}"

    def address(self, real: str) -> str:
        """Free-text address field: '12 Main St, Springfield, IL 62704' -> fake with the same shape."""
        csz = CITY_STATE_ZIP_RE.search(real)
        if csz:
            return self.street(real[:csz.start()].rstrip(", ")) + ", " + self.city_state_zip(csz.group(0))
        return self.street(real)

    def facility(self, real: str) -> str:
        return match_case(real, self._pick("facilities", "facilities", real))

    def date(self, real: str) -> str:
        lo, hi = self.p.get("dob_year_range", [1935, 2015])
        y = self.rng.randint(lo, hi)
        m = self.rng.randint(1, 12)
        d = self.rng.randint(1, 28)
        return format_like(real, dt.date(y, m, d))

    # ---- dispatcher -----------------------------------------------------------------
    def fake(self, cat: str, real: str) -> str:
        known = self.known(cat, real)
        if known is not None:
            return known
        fn = {
            "name": self.person_name, "provider": self.person_name,
            "dob": self.date, "date": self.date,
            "phone": self.phone, "ssn": self.ssn, "zip": self.zip,
            "mrn": self.identifier, "insurance_id": self.identifier, "provider_id": self.identifier,
            "email": self.email, "address": self.address, "city": self.city,
            "city_state_zip": self.city_state_zip, "facility": self.facility,
        }[cat]
        return self.remember(cat, real, fn(real))


def match_case(template: str, value: str) -> str:
    letters = [c for c in template if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and len(letters) > 1:
        return value.upper()
    if letters and all(c.islower() for c in letters):
        return value.lower()
    return value


def fill_digits(template: str, digits: str) -> str:
    """Replace the digits of `template` one by one with `digits`, keep all other characters."""
    out, i = [], 0
    for ch in template:
        if ch.isdigit() and i < len(digits):
            out.append(digits[i]); i += 1
        else:
            out.append(ch)
    return "".join(out)


def format_like(real: str, d: dt.date) -> str:
    """Render date d in the same textual format as `real`."""
    s = real.strip()
    m = re.fullmatch(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})", s)
    if m:
        a, sep, b, y = m.groups()
        # assume US order (MM/DD) unless the first number cannot be a month
        first, second = (d.month, d.day) if int(a) <= 12 else (d.day, d.month)
        fa = str(first).zfill(len(a)) if len(a) == 2 else str(first)
        fb = str(second).zfill(len(b)) if len(b) == 2 else str(second)
        fy = str(d.year) if len(y) == 4 else str(d.year)[-2:]
        return f"{fa}{sep}{fb}{sep}{fy}"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return f"{d.year}-{d.month:02d}-{d.day:02d}"
    mon_full, mon_abbr = calendar.month_name[d.month], calendar.month_abbr[d.month]
    m = re.fullmatch(r"([A-Za-z]+)(\.?)\s+(\d{1,2})(,?)\s+(\d{4})", s)
    if m:
        name = mon_full if len(m.group(1)) > 4 else mon_abbr
        return f"{match_case(m.group(1), name)}{m.group(2)} {d.day}{m.group(4)} {d.year}"
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)(\.?)(,?)\s+(\d{4})", s)
    if m:
        name = mon_full if len(m.group(2)) > 4 else mon_abbr
        return f"{d.day} {match_case(m.group(2), name)}{m.group(3)}{m.group(4)} {d.year}"
    return d.strftime("%m/%d/%Y")


# --------------------------------------------------------------------------------------
# Page text model: characters with positions, grouped into visual lines
# --------------------------------------------------------------------------------------
# look-alike characters that PDFs often use; normalised so the patterns still match
NORMALIZE = {"\u00ad": "-", "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
             "\u2212": "-", "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2019": "'", "\u2018": "'"}


@dataclass
class Char:
    c: str
    bbox: tuple
    origin: tuple
    size: float
    font: str
    flags: int
    color: int


@dataclass
class Line:
    text: str
    chars: list  # same length as text; None for virtual separators
    y: float
    size: float

    def cells(self):
        """Split on tab (large horizontal gaps) -> list of (start, end) index ranges."""
        out, start = [], 0
        for i, ch in enumerate(self.text + "\t"):
            if ch == "\t":
                if self.text[start:i].strip():
                    s = start + len(self.text[start:i]) - len(self.text[start:i].lstrip())
                    e = start + len(self.text[start:i].rstrip())
                    out.append((s, e))
                start = i + 1
        return out

    def x_range(self, s: int, e: int):
        boxes = [c.bbox for c in self.chars[s:e] if c is not None and c.c.strip()]
        if not boxes:
            return None
        return min(b[0] for b in boxes), max(b[2] for b in boxes)


def page_lines(page, textpage=None) -> list[Line]:
    """textpage: an OCR text page for scanned pages; None = the PDF's own text."""
    field_rects = [w.rect for w in (page.widgets() or [])]
    if isinstance(textpage, dict):          # words from the tesseract program (see ocr_page)
        raw = textpage
    elif textpage is not None:
        raw = page.get_text("rawdict", textpage=textpage)
    else:
        # TEXT_INHIBIT_SPACES: no made-up spaces from MuPDF; word gaps are measured below instead
        # (otherwise letter-spaced text comes out as "P a t i e n t")
        raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES
                            | getattr(pymupdf, "TEXT_INHIBIT_SPACES", 0))
    chars: list[Char] = []
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    b = ch["bbox"]
                    mid = pymupdf.Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
                    if any(mid in r for r in field_rects):
                        continue
                    chars.append(Char(NORMALIZE.get(ch["c"], ch["c"]), tuple(ch["bbox"]), tuple(ch["origin"]),
                                      span["size"], span["font"], span["flags"], span["color"]))
    # group by baseline
    chars.sort(key=lambda c: (round(c.origin[1], 1), c.bbox[0]))
    groups: list[list[Char]] = []
    for ch in chars:
        if groups and abs(groups[-1][0].origin[1] - ch.origin[1]) <= max(1.0, 0.3 * ch.size):
            groups[-1].append(ch)
        else:
            groups.append([ch])
    lines = []
    for g in groups:
        g.sort(key=lambda c: c.bbox[0])
        # letter-spaced text ("P a t i e n t"): measure the normal gap between letters on this
        # line, so only gaps clearly wider than that count as word breaks / cell breaks
        gaps = sorted(b.bbox[0] - a.bbox[2] for a, b in zip(g, g[1:]) if a.c.strip() and b.c.strip())
        track = gaps[len(gaps) // 2] if len(gaps) >= 5 else 0.0
        track = track if track > 0.12 * max(c.size for c in g) else 0.0
        text, mapped = [], []
        prev = None
        for ch in g:
            if prev is not None:
                gap = ch.bbox[0] - prev.bbox[2] - track
                if gap > 1.2 * ch.size:
                    text.append("\t"); mapped.append(None)
                elif gap > 0.25 * ch.size and ch.c != " " and prev.c != " ":
                    text.append(" "); mapped.append(None)
            text.append(ch.c); mapped.append(ch)
            prev = ch
        size = max(c.size for c in g)
        lines.append(Line("".join(text), mapped, g[0].origin[1], size))
    return lines


# --------------------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------------------
@dataclass
class Rules:
    enabled: set
    regex_anywhere: list
    all_dates: bool
    labels: dict  # label_lower -> category
    label_re: re.Pattern
    never_words: set
    first_names: set = field(default_factory=set)


def load_rules(path: Path, cli_categories: list | None, all_dates: bool) -> Rules:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    enabled = set(cli_categories or cfg["enabled_categories"])
    labels = {}
    for cat, lst in cfg["labels"].items():
        if cat in enabled:
            for lab in lst:
                labels[lab.lower()] = cat
    alternation = "|".join(re.escape(l) for l in sorted(labels, key=len, reverse=True))
    label_re = re.compile(rf"(?:(?<=^)|(?<=[\s\t(|]))({alternation})(?=\s*[:#]|\s*$|\t)", re.IGNORECASE)
    regex_any = [r for r in cfg.get("regex_anywhere", [])
                 if REGEX_CATEGORIES[r][0] in enabled or (r == "city_state_zip" and "address" in enabled)]
    return Rules(enabled, regex_any, all_dates or cfg.get("replace_all_dates", False), labels, label_re,
                 {w.lower() for w in cfg.get("never_replace_words", [])},
                 {w.lower() for w in cfg.get("common_first_names", [])})


def clean_value(cat: str, value: str) -> str | None:
    v = value.strip().strip(":#|").strip()
    v = re.sub(r"[\s,;_|~-]+$", "", v)  # trailing separators and OCR noise
    if not v or v.lower() in {"n/a", "na", "none", "-", "--", "unknown", "null"}:
        return None
    if cat == "dob":
        m = DATE_RE.search(v)
        return m.group(0) if m else None
    if cat == "phone":
        m = PHONE_RE.search(v)
        return m.group(0) if m else None
    if cat == "email":
        m = EMAIL_RE.search(v)
        return m.group(0) if m else None
    if cat == "ssn":
        m = re.search(r"\d{3}-?\d{2}-?\d{4}", v)
        return m.group(0) if m else None
    if cat in ("mrn", "insurance_id", "provider_id"):
        m = re.search(r"[A-Za-z0-9][A-Za-z0-9-]{2,}", v)
        return m.group(0) if (m and re.search(r"\d", m.group(0))) else None
    if cat == "zip":
        m = re.search(r"\d{5}(?:-\d{4})?", v)
        return m.group(0) if m else None
    if cat in ("name", "provider"):
        if re.search(r"\d", v) or len(v) > 60:
            return None
        if len(v.split()) > 6:
            return None
        return v
    return v if len(v) >= 2 else None


@dataclass
class Findings:
    values: dict = field(default_factory=dict)       # (cat, value) -> count of detections
    name_tokens: set = field(default_factory=set)    # lower-case name parts (len >= 2)
    label_hits: dict = field(default_factory=dict)   # for --debug: label word -> times seen (no values)

    def hit(self, label: str, how: str):
        key = f"{label} ({how})"
        self.label_hits[key] = self.label_hits.get(key, 0) + 1

    def add(self, cat, value, rules: Rules):
        if value is None:
            return
        if cat in ("name", "provider", "facility", "city", "address"):
            words = [w.strip(".:#").lower() for w in value.split()]
            if words and (words[0] in rules.never_words or value.strip().rstrip(":").lower() in rules.labels
                          or rules.label_re.match(value.strip())):
                return  # "Phone", "Fax:", "DOB ..." is a field label, not a person or place
        self.values[(cat, value)] = self.values.get((cat, value), 0) + 1
        if cat in ("name", "provider"):
            for tok in [x for w in re.split(r"[\s,]+", value) for x in ([w] + (w.split("-") if "-" in w else []))]:
                t = tok.strip(".").lower()
                if len(t) >= 2 and t not in NAME_TITLES and t not in NAME_SUFFIXES and t not in rules.never_words \
                        and re.fullmatch(r"[a-z'\-]+", t):
                    self.name_tokens.add(t)


def field_category(field_name: str, rules: Rules) -> str | None:
    """Form field names like 'txtPatientName', 'patient_dob', 'MRN_1' -> category."""
    n = re.sub(r"([a-z])([A-Z])", r"\1 \2", field_name)          # camelCase -> camel Case
    n = re.sub(r"[^A-Za-z#]+", " ", n).strip().lower()
    n = re.sub(r"^(txt|fld|tb|text|field|frm|input)\s+", "", n)
    if n in rules.labels:
        return rules.labels[n]
    squeezed = n.replace(" ", "")
    for lab, cat in rules.labels.items():
        if lab.replace(" ", "") == squeezed:
            return cat
    best = None  # the label that ends furthest right wins: "patient dob" -> dob
    for lab, cat in rules.labels.items():
        for m in re.finditer(rf"(?<![a-z]){re.escape(lab)}(?![a-z])", n):
            key = (m.end(), len(lab))
            if best is None or key > best[0]:
                best = (key, cat)
    return best[1] if best else None


def looks_like_value(text: str, rules: Rules) -> bool:
    t = text.strip().rstrip(":").strip().lower()
    return bool(t) and t not in rules.labels


def cell_below(lines: list[Line], li: int, x0: float, rules: Rules):
    """The text right under a label ("Patient Name:" on one line, the value on the next)."""
    ln = lines[li]
    if li + 1 >= len(lines):
        return None
    nxt = lines[li + 1]
    if nxt.y - ln.y > 2.6 * max(ln.size, nxt.size):
        return None
    for s, e in nxt.cells():
        xr = nxt.x_range(s, e)
        if xr and abs(xr[0] - x0) <= 1.5 * nxt.size:
            val = nxt.text[s:e]
            if rules.label_re.match(val.strip()) and re.match(r"[^:]*:", val):
                return None  # the next line is another "Label:" - the value was empty
            return val if looks_like_value(val, rules) else None
    return None


def looks_like_table_header(lines: list[Line], li: int, rules: Rules) -> bool:
    """True if the next line is a data row aligned under this line's cells (no labels in it)."""
    ln = lines[li]
    if li + 1 >= len(lines):
        return False
    nxt = lines[li + 1]
    if nxt.y - ln.y > 2.6 * max(ln.size, nxt.size):
        return False
    ncells = nxt.cells()
    if len(ncells) < 2 or any(not looks_like_value(nxt.text[s:e], rules) for s, e in ncells):
        return False
    xs = [xr[0] for xr in (ln.x_range(s, e) for s, e in ln.cells()) if xr]
    nx = [xr[0] for xr in (nxt.x_range(s, e) for s, e in ncells) if xr]
    aligned = sum(1 for x in nx if any(abs(x - y) <= nxt.size for y in xs))
    return aligned >= 2


NAME_WORD = r"[A-Z][A-Za-z'\u2019-]+"
TITLE_NAME_RE = re.compile(rf"\b((?:Dr|Mr|Mrs|Ms|Miss|Prof)\.?\s+{NAME_WORD}(?:\s+{NAME_WORD}){{0,2}})")
CRED_NAME_RE = re.compile(
    rf"\b({NAME_WORD}(?:\s+[A-Z]\.?)?\s+{NAME_WORD}),?\s+(?:MD|DO|NP|RN|PA-C|PA|FNP-C|FNP|APRN|DNP|PhD|LPN|CNA|DDS|PharmD|MPH|MSN|BSN)\b")
PAIR_RE = re.compile(rf"\b({NAME_WORD})( [A-Z]\.)? ({NAME_WORD})\b")


def _detect_free_names(text: str, rules: Rules, found: Findings) -> None:
    """Names with no label: 'Dr. Smith', 'Jane Doe, RN', and 'First Last' when First is a common first name."""
    def ok(s):
        return all(w.strip(".").lower() not in rules.never_words for w in s.split())
    for m in TITLE_NAME_RE.finditer(text):
        v = m.group(1).strip()
        if ok(v):
            found.add("provider" if re.match(r"(Dr|Prof)", v) else "name", v, rules)
    for m in CRED_NAME_RE.finditer(text):
        if ok(m.group(1)):
            found.add("provider", m.group(1), rules)
    for m in PAIR_RE.finditer(text):
        if m.group(1).lower() in rules.first_names and ok(m.group(0)) and m.group(3).lower() not in rules.first_names:
            found.add("name", m.group(0).strip(), rules)


SURNAME = r"[A-Z][A-Za-z'\u2019]+(?:-[A-Z][A-Za-z'\u2019]+)?"
UPPER_COMMA_RE = re.compile(r"\b([A-Z][A-Z'\u2019-]{2,}),\s*([A-Z][A-Z'\u2019-]{2,}(?:\s[A-Z][A-Z'\u2019-]{2,})?)\b")
CELL_COMMA_RE = re.compile(rf"^{SURNAME},\s*[A-Z][A-Za-z'\u2019]{{2,}}(?:\s[A-Z][A-Za-z'\u2019]+)?$")
NOT_A_GIVEN_NAME = {"UNSPECIFIED", "OTHER", "NOS", "NEC", "UNKNOWN", "BILATERAL", "ACUTE", "CHRONIC", "WITH", "WITHOUT",
                    "AND", "OR", "NOT", "SPECIFIED", "GA", "FL", "NC", "SC", "AL", "TN", "TX", "CA", "NY"}
WRAP_SURNAME_RE = re.compile(rf"^{SURNAME},$")
WRAP_GIVEN_RE = re.compile(r"^[A-Z][A-Za-z'\u2019]+(?:\s[A-Z][A-Za-z'\u2019]+)?$")


def _detect_surname_first(lines: list, rules: Rules, found: Findings) -> None:
    """'SMITH, JOHN' anywhere; 'Doe, Jane' as a table cell; 'Doe,' + 'Jane Mary' on two lines;
    and the ZIP+4 tail ('30044-' at the end of a line, '2940' alone on the next)."""
    def ok(s):
        return all(w.strip(".,").lower() not in rules.never_words for w in s.split())
    for li in range(len(lines) - 2):
        c1 = lines[li].text.split("\t")
        c1 = next((c.strip() for c in c1 if re.fullmatch(rf"{SURNAME}-", c.strip())), None)
        c2 = lines[li + 1].text.split("\t")[0].strip()
        c3 = lines[li + 2].text.split("\t")[0].strip()
        if c1 and WRAP_SURNAME_RE.match(c2) and re.fullmatch(NAME_WORD, c3) and c3.lower() in rules.first_names:
            found.add("name", f"{c1}{c2} {c3}", rules)   # "Besong-" / "Malange," / "Betty" in a table row
    for li, ln in enumerate(lines):
        text = ln.text.replace("\t", "  ")
        for m in UPPER_COMMA_RE.finditer(text):
            if re.search(r"[A-Z]{2,}\s$", text[max(0, m.start() - 12):m.start()]) or \
                    m.group(2).split()[0] in NOT_A_GIVEN_NAME:
                continue   # "ACUTE KIDNEY FAILURE, UNSPECIFIED": part of an all-caps phrase, not a name
            tail = text[m.end():m.end() + 6]
            if m.group(1) in STREET_SUFFIX.split("|") or re.match(r",\s*[A-Z]{2}\b", tail):
                continue   # "...BRAYS MILL TRCE, LAWRENCEVILLE, GA" is an address
            if ok(m.group(0)):
                found.add("name", f"{m.group(1)}, {m.group(2)}", rules)
        for cell in re.split(r"\t|\s{3,}", ln.text):
            c = cell.strip()
            if CELL_COMMA_RE.match(c) and ok(c):
                found.add("name", c, rules)
        nxt = next((l for l in lines[li + 1:li + 4] if l.text.strip()), None)
        if nxt is not None:
            a, b = ln.text.strip(), nxt.text.strip()
            if WRAP_SURNAME_RE.match(a) and WRAP_GIVEN_RE.match(b) and ok(a + " " + b):
                found.add("name", f"{a} {b}", rules)
            if re.search(r"\d{5}-(?=\t|\s*$)", ln.text) and re.fullmatch(r"\d{4}", b.split("\t")[0].strip()):
                b = b.split("\t")[0].strip()
                found.add("mrn", b, rules)   # replaced by a random 4-digit number


def _detect_title_surname_first(lines: list, rules: Rules, found: Findings) -> None:
    """'Ortiz, Johana' / 'Besong-' 'Malange,' 'Betty' (wrapped): accepted when the given name is a common first name."""
    joined = "\n".join(l.text.replace("\t", "  ").strip() for l in lines)
    joined = re.sub(r"-\n", "-", joined)
    joined = re.sub(r",\n", ", ", joined)
    for m in re.finditer(rf"\b({SURNAME}),\s*({NAME_WORD})(?:\s+({NAME_WORD}))?", joined):
        if m.group(2).lower() in rules.first_names and all(w.lower() not in rules.never_words for w in m.groups() if w):
            v = f"{m.group(1)}, {m.group(2)}"
            found.add("name", v, rules)


FORMAT_CHECKED = {"dob", "mrn", "insurance_id", "ssn", "phone", "zip", "provider_id", "email"}


def _detect_header_below(lines: list, rules: Rules, found: Findings) -> None:
    """Scanned forms: a header cell ("Birthdate", "Medical Record #", "Social Security #") with its value
    in the cell right below. Only values that look right for the category are taken (a date for a
    date of birth, an ID with digits for a record number ...), so a wrong header cannot swallow text."""
    norm = {re.sub(r"[\s:#.()\-]", "", k.lower()): v for k, v in rules.labels.items() if v in FORMAT_CHECKED}
    for li, ln in enumerate(lines):
        for s, e in ln.cells():
            cat = None
            for part in re.split(r"[|~\[\]]", ln.text[s:e]):       # OCR often glues "Sex | Birthdate" into one cell
                cat = norm.get(re.sub(r"[\s:#.()\-]", "", part.lower())) or cat
            xr = ln.x_range(s, e)
            if not cat or not xr:
                continue
            cx, lw = (xr[0] + xr[1]) / 2, xr[1] - xr[0]
            for nxt in lines[li + 1:li + 3]:
                if nxt.y - ln.y > 3.0 * max(ln.size, nxt.size):
                    break
                hit = False
                for s2, e2 in nxt.cells():
                    xr2 = nxt.x_range(s2, e2)
                    if not xr2:
                        continue
                    cx2, w2 = (xr2[0] + xr2[1]) / 2, xr2[1] - xr2[0]
                    if abs(cx - cx2) <= 0.6 * max(lw, w2):
                        v = clean_value(cat, nxt.text[s2:e2])
                        if v:
                            found.hit(ln.text[s:e].strip(), "header + value below (scan)")
                            found.add(cat, v, rules)
                            hit = True
                if hit:
                    break


def detect_on_lines(lines: list[Line], rules: Rules, found: Findings, tables: bool = True):
    # 1) inline labels: "Label: value", "Label:" with the value underneath, "Label<gap>value"
    for li, ln in enumerate(lines):
        matches = list(rules.label_re.finditer(ln.text))
        cells = ln.cells()
        label_cells = [c for c in cells if ln.text[c[0]:c[1]].strip().rstrip(":").strip().lower() in rules.labels]
        for i, m in enumerate(matches):
            cat = rules.labels[m.group(1).lower()]
            after = m.end()
            sep = re.match(r"\s*[:#]\s*", ln.text[after:])
            if not sep:
                # "Patient Name<gap>Thompson": label is a whole cell, the value is the next cell.
                # Only for key/value rows (at least every 2nd cell is a label), not table headers.
                idx = next((k for k, (cs, ce) in enumerate(cells) if cs <= m.start(1) and m.end(1) == ce), None)
                if idx is not None and idx + 1 < len(cells) and 2 * len(label_cells) >= len(cells) \
                        and not looks_like_table_header(lines, li, rules):
                    vs, ve = cells[idx + 1]
                    if looks_like_value(ln.text[vs:ve], rules):
                        found.hit(m.group(1), "label + next cell")
                        found.add(cat, clean_value(cat, ln.text[vs:ve]), rules)
                continue  # otherwise it may be a table header, handled below
            nxt_label = matches[i + 1].start() if i + 1 < len(matches) else len(ln.text)
            if not ln.text[after + sep.end():nxt_label].strip():
                # nothing after "Label:" on this line -> the value may be on the line below
                xr = ln.x_range(m.start(1), m.end(1))
                below = cell_below(lines, li, xr[0], rules) if xr else None
                if below:
                    found.hit(m.group(1), "label + value below")
                    found.add(cat, clean_value(cat, below), rules)
                else:
                    found.hit(m.group(1), "label with no value found")
                continue
            if "\t" in sep.group(0) and sep.group(0).count(" ") >= 2:
                found.hit(m.group(1), "empty value box")
                continue  # "Previous Name:   <tab>Advance": an empty field, the next cell is another field
            found.hit(m.group(1), "label: value")
            start = after + sep.end()
            end = len(ln.text)
            if i + 1 < len(matches):
                end = min(end, matches[i + 1].start())
            # stop at a wide run of spaces or at another "Something:" label we do not know
            stop = re.search(r"\s{3,}|\s(?=[A-Z][A-Za-z.]*(?:\s[A-Za-z.]+){0,3}\s?:)", ln.text[start:end])
            if stop and stop.start() > 0:
                end = start + stop.start()
            tab = ln.text.find("\t", start)
            if tab != -1 and ln.text[start:tab].strip():
                end = min(end, tab)
            elif tab != -1 and not ln.text[after:tab].strip(" :#") and ln.text[after:tab].count(" ") >= 2:
                continue  # "Previous Name:   <tab>": an empty value box, the next cell belongs to another field
            elif tab != -1:  # value is in the next cell: "Label:<gap>value"
                nxt = ln.text.find("\t", tab + 1)
                end = min(end, nxt if nxt != -1 else len(ln.text))
            found.add(cat, clean_value(cat, ln.text[start:end]), rules)

    # 2) table headers: a line with >= 2 cells that are exactly known labels
    # (not for OCR text: the rows of a scanned form are not reliable enough, and one wrong
    #  "Address" column would swallow whole sections, e.g. all diagnosis rows)
    for li, ln in enumerate(lines if tables else []):
        cells = ln.cells()
        header_cols = []
        for s, e in cells:
            label = ln.text[s:e].strip().rstrip(":").strip().lower()
            xr = ln.x_range(s, e)
            if xr:
                header_cols.append((xr[0], xr[1], rules.labels.get(label)))
        if sum(1 for h in header_cols if h[2]) < 2 or len(header_cols) < 2:
            continue
        header_cols.sort()
        # column boundaries: midpoint between neighbouring headers
        bounds = []
        for k, (x0, x1, cat) in enumerate(header_cols):
            left = -1e9 if k == 0 else (header_cols[k - 1][1] + x0) / 2
            right = 1e9 if k == len(header_cols) - 1 else (x1 + header_cols[k + 1][0]) / 2
            bounds.append((left, right, cat))
        prev_y = ln.y
        spacing = None
        for row in lines[li + 1:]:
            gap = row.y - prev_y
            spacing = spacing or gap
            if gap > 2.5 * max(spacing, row.size):
                break  # end of table
            row_cells = row.cells()
            row_labels = sum(1 for s, e in row_cells
                             if row.text[s:e].strip().rstrip(":").lower() in rules.labels)
            if row_labels >= 2:
                break  # next table header
            for s, e in row_cells:
                xr = row.x_range(s, e)
                if not xr:
                    continue
                cx = (xr[0] + xr[1]) / 2
                for left, right, cat in bounds:
                    if left <= cx < right and cat:
                        found.add(cat, clean_value(cat, row.text[s:e]), rules)
            prev_y = row.y

    if not tables:
        _detect_header_below(lines, rules, found)

    # 3) patterns anywhere
    _detect_surname_first(lines, rules, found)
    _detect_title_surname_first(lines, rules, found)
    for ln in lines:
        _detect_free_names(ln.text.replace("\t", "  "), rules, found)
        for key in rules.regex_anywhere:
            cat, rx = REGEX_CATEGORIES[key]
            for m in rx.finditer(ln.text.replace("\t", "  ")):
                found.add(cat, m.group(0).strip(), rules)
        if rules.all_dates:
            for m in DATE_RE.finditer(ln.text):
                found.add("date", m.group(0), rules)


# --------------------------------------------------------------------------------------
# Replacement
# --------------------------------------------------------------------------------------
CATEGORY_PRIORITY = ["email", "ssn", "address", "city_state_zip", "phone", "dob", "date", "mrn", "provider_id",
                     "insurance_id", "zip", "facility", "provider", "name", "city"]


def build_patterns(found: Findings, faker: Faker):
    """Compile one search list: (regex, category, function real->fake), longest values first."""
    items = []
    for (cat, value) in found.values:
        flags = re.IGNORECASE if cat in ("name", "provider", "city", "facility", "email") else 0
        rx = re.compile(r"(?<![\w])" + re.escape(value).replace(r"\ ", r"\s+") + r"(?![\w])", flags)
        items.append((len(value), CATEGORY_PRIORITY.index(cat) if cat in CATEGORY_PRIORITY else 99, rx, cat))
    items.sort(key=lambda t: (-t[0], t[1]))
    pats = [(rx, cat) for _, _, rx, cat in items]
    # standalone parts of person names, e.g. "Mrs. Smith" or "SMITH" in a narrative
    for tok in sorted(found.name_tokens, key=len, reverse=True):
        pats.append((re.compile(r"(?<![\w])" + re.escape(tok) + r"(?![\w])", re.IGNORECASE), "name_part"))
    return pats


def find_replacements(text: str, pats, faker: Faker, found: Findings, counts: dict):
    """Return non-overlapping (start, end, fake, category) for a piece of text."""
    taken = [False] * len(text)
    reps = []
    flat = text.replace("\t", " ")
    for rx, cat in pats:
        for m in rx.finditer(flat):
            s, e = m.span()
            if any(taken[s:e]):
                continue
            real = m.group(0)
            if cat == "name_part":
                if real.islower():  # "will", "may" in normal prose are not names
                    continue
                fake = match_case(real, faker.name_token(real, guess_role(real, found)))
            elif cat in ("name", "provider", "city", "facility"):
                norm = " ".join(real.split()).lower()
                canonical = real if (cat, real) in found.values else next(
                    (v for (c, v) in found.values if c == cat and " ".join(v.split()).lower() == norm), real)
                fake = match_case(real, faker.fake(cat, canonical))
            else:
                fake = faker.fake(cat, " ".join(real.split()) if (cat, real) not in found.values else real)
            for i in range(s, e):
                taken[i] = True
            reps.append((s, e, fake, "name" if cat == "name_part" else cat))
            counts[reps[-1][3]] = counts.get(reps[-1][3], 0) + 1
    return sorted(reps)


def guess_role(token: str, found: Findings) -> str:
    t = token.lower()
    for (cat, value) in found.values:
        if cat in ("name", "provider"):
            words = [w.strip(".").lower() for w in re.split(r"[\s,]+", value) if w]
            words = [w for w in words if w not in NAME_TITLES and w not in NAME_SUFFIXES and len(w) > 1]
            if t in words:
                if "," in value and len(value.split(",")[0].split()) == 1:
                    return "last" if words.index(t) == 0 else "first"
                return "last" if words.index(t) == len(words) - 1 and len(words) > 1 else "first"
    return "last"


def rgb(color_int: int):
    return ((color_int >> 16) & 255) / 255, ((color_int >> 8) & 255) / 255, (color_int & 255) / 255


# --------------------------------------------------------------------------------------
# Photographs: covered with a black box (the pixels underneath are removed)
# --------------------------------------------------------------------------------------
def _tone_stats(samples, w: int, h: int, x0: int, y0: int, x1: int, y1: int):
    """Fraction of mid-tone pixels (a photo: many, text/lines: few) in a pixel box of a gray image."""
    mid = n = 0
    for y in range(y0, min(y1, h)):
        row = samples[y * w + x0: y * w + min(x1, w)]
        n += len(row)
        mid += sum(1 for v in row if 50 <= v <= 215)
    return mid / n if n else 0.0


def photo_regions(page) -> list:
    """Rectangles of photographs on the page: pictures placed on a text page, or - on a scan,
    where the whole page is one picture - blocks of continuous tone (a face, a ID photo)."""
    dpi = 100
    k = 72.0 / dpi
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, annots=False)
    w, h, samples = pix.width, pix.height, pix.samples
    page_area = page.rect.get_area()
    rects = []
    whole_page_image = False
    try:
        infos = page.get_image_info()
    except Exception:
        infos = []
    if len(infos) > 6:                          # a scan stored in many strips: no single picture is a photo
        whole_page_image, infos = True, []
    for im in infos:
        r = pymupdf.Rect(im["bbox"]) & page.rect
        if r.is_empty or r.width < 30 or r.height < 30:
            continue
        if r.get_area() > 0.5 * page_area:
            whole_page_image = True
            continue
        box = (int(r.x0 / k), int(r.y0 / k), int(r.x1 / k), int(r.y1 / k))
        if _tone_stats(samples, w, h, *box) >= 0.45:
            rects.append(r)
    if whole_page_image:                       # a scan: look for continuous-tone areas inside it
        B = 14                                  # block size in pixels
        gw, gh = (w + B - 1) // B, (h + B - 1) // B
        hot = set()
        for gy in range(gh):
            for gx in range(gw):
                if _tone_stats(samples, w, h, gx * B, gy * B, gx * B + B, gy * B + B) >= 0.55:
                    hot.add((gx, gy))
        # erosion: a block stays only if its neighbours are continuous tone too - this drops grey
        # table bars, lines and text (thin), and keeps the big solid area of a photograph
        hot0 = set(hot)
        hot = {(x, y) for (x, y) in hot
               if all((x + dx, y + dy) in hot for dx in (-1, 0, 1) for dy in (-1, 0, 1))}
        seen = set()
        for start in sorted(hot):
            if start in seen:
                continue
            comp, stack = [], [start]
            seen.add(start)
            while stack:
                c = stack.pop()
                comp.append(c)
                for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nb = (c[0] + d[0], c[1] + d[1])
                    if nb in hot and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            xs = [c[0] for c in comp]; ys = [c[1] for c in comp]
            bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            # the exact extent of the photo: the longest run of rows / columns that are mostly
            # continuous tone (so a dark title bar or a grey header row next to it is not included)
            def longest_run(vals, thr):
                best, cur = (0, -1, -1), None
                for i, v in enumerate(vals):
                    if v >= thr:
                        cur = (cur[0], i) if cur else (i, i)
                        if cur[1] - cur[0] + 1 > best[0]:
                            best = (cur[1] - cur[0] + 1, cur[0], cur[1])
                    else:
                        cur = None
                return best
            gx0, gx1, gy0, gy1 = min(xs) - 1, max(xs) + 1, min(ys) - 1, max(ys) + 1
            rows = [sum((x, y) in hot0 for x in range(gx0, gx1 + 1)) / (gx1 - gx0 + 1) for y in range(gy0, gy1 + 1)]
            _, a, b = longest_run(rows, 0.5)
            if b < 0:
                continue
            ry0, ry1 = gy0 + a, gy0 + b
            cols = [sum((x, y) in hot0 for y in range(ry0, ry1 + 1)) / (ry1 - ry0 + 1) for x in range(gx0, gx1 + 1)]
            _, a, b = longest_run(cols, 0.5)
            if b < 0:
                continue
            rx0, rx1 = gx0 + a, gx0 + b
            r = pymupdf.Rect(rx0 * B * k - 2, ry0 * B * k - 2, (rx1 + 1) * B * k + 2, (ry1 + 1) * B * k + 2) & page.rect
            if len(comp) >= 12 and len(comp) >= 0.4 * bw * bh and min(r.width, r.height) >= 60 and r.get_area() >= 0.012 * page_area:
                rects.append(r)
    return rects


def anonymize_page(page, pats, faker, found, counts, textpage=None, image_page=False, outlines=False):
    """image_page=True for scans: the pixels under the original text are blanked (white),
    because there the text is part of the picture, then the fake text is written on top."""
    lines = page_lines(page, textpage)
    photos = photo_regions(page)
    for pr in photos:   # never cover a printed caption/header just below the photo (e.g. "Resident Name")
        for ln in lines:
            cs = [c for c in ln.chars if c is not None and c.c.strip()]
            if not cs or sum(c.c.isalpha() for c in cs) < 0.75 * len(cs) or not re.search(r"[A-Za-z]{5,}", ln.text):
                continue
            lx0, ly0 = min(c.bbox[0] for c in cs), min(c.bbox[1] for c in cs)
            if lx0 < pr.x1 and max(c.bbox[2] for c in cs) > pr.x0 and ly0 >= pr.y0 + 0.65 * pr.height:
                pr.y1 = min(pr.y1, ly0 - 1)
    photos = [pr for pr in photos if pr.height >= 20]
    for pr in photos:
        page.add_redact_annot(pr, fill=(0, 0, 0))
    if photos:
        counts["photo"] = counts.get("photo", 0) + len(photos)
    inserts = []
    for ln in lines:
        for s, e, fake, cat in find_replacements(ln.text, pats, faker, found, counts):
            chars = [c for c in ln.chars[s:e] if c is not None]
            if not chars:
                continue
            x0 = min(c.bbox[0] for c in chars); x1 = max(c.bbox[2] for c in chars)
            y0 = min(c.bbox[1] for c in chars); y1 = max(c.bbox[3] for c in chars)
            h = y1 - y0
            if image_page:  # cover the whole word on the image, with a small margin
                rect = pymupdf.Rect(x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5)
                page.add_redact_annot(rect, fill=(1, 1, 1))
            else:
                rect = pymupdf.Rect(x0 + 0.3, y0 + 0.2 * h, x1 - 0.3, y1 - 0.2 * h)
                page.add_redact_annot(rect, fill=False)
            # room until the next character on this line that we keep
            nxt = [c.bbox[0] for c in ln.chars[e:] if c is not None and c.c.strip()]
            room = (min(nxt) - x0 - 2) if nxt else (page.rect.width - 20 - x0)
            first = chars[0]
            if image_page:  # OCR font data is unreliable: size from the word height, black text
                size = max(5.0, (y1 - y0) * 1.1)
                baseline = y1 - 0.18 * (y1 - y0)
                first = Char(first.c, first.bbox, (first.origin[0], baseline), size, "helv", 0, 0)
            inserts.append((first, x0, max(room, x1 - x0), fake))
    if not inserts and not photos:
        return
    # outlines=True: the letters are drawn shapes, so shapes fully inside a replaced word are removed
    graphics = getattr(pymupdf, "PDF_REDACT_LINE_ART_REMOVE_IF_COVERED" if outlines else "PDF_REDACT_LINE_ART_NONE", 0)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS if (image_page or photos) else pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=graphics,
                          text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 0))
    for ch, x0, room, fake in inserts:
        bold = bool(ch.flags & 16) or "bold" in ch.font.lower()
        font = "hebo" if bold else "helv"
        size = ch.size
        width = pymupdf.get_text_length(fake, fontname=font, fontsize=size)
        if width > room > 0:
            size = max(size * room / width, size * 0.55)
        page.insert_text((x0, ch.origin[1]), fake, fontsize=size, fontname=font, color=rgb(ch.color))


def anonymize_string(s: str, pats, faker, found, counts) -> str:
    if not s:
        return s
    out = s
    for st, en, fake, _ in reversed(find_replacements(s, pats, faker, found, counts)):
        out = out[:st] + fake + out[en:]
    return out


# --------------------------------------------------------------------------------------
# Whole document
# --------------------------------------------------------------------------------------
def page_kind(page) -> str:
    """'text'  - normal PDF text.
    'scan'     - image only, no text layer (needs OCR).
    'scan_text'- a scan that already has a (often invisible) text layer, e.g. a 'searchable PDF'.
                 The text layer is used, and the image pixels under it are blanked too."""
    return page_info(page)["kind"]


def page_info(page) -> dict:
    """Structure of a page, never its content. Also used by --debug.
    Extra kinds (both need OCR, like scans):
      'vector'  - no text and no picture, but many drawn shapes: the text was turned into outlines.
      'garbled' - there is text, but most characters cannot be decoded (font without a character map)."""
    text = page.get_text("text").strip()
    area = abs(page.rect) or 1
    covered = 0.0
    n_images = 0
    for img in page.get_images(full=True):
        for r in page.get_image_rects(img[0]):
            n_images += 1
            covered += abs(r & page.rect) / area   # sum: some scanners cut a page into strips
    covered = min(covered, 1.0)
    try:
        n_draw = len(page.get_cdrawings())
    except Exception:
        n_draw = len(page.get_drawings())
    visible = [c for c in text if not c.isspace()]
    bad = sum(1 for c in visible if c == "\ufffd" or (ord(c) < 32))
    d = page.get_text("dict")
    spans = [sp for b in d.get("blocks", []) for l in b.get("lines", []) for sp in l.get("spans", [])]
    lines_txt = [ln for ln in text.splitlines() if ln.strip()]
    info = {"chars": len(visible), "unreadable_chars": bad, "images": n_images,
            "width": round(page.rect.width), "height": round(page.rect.height), "rotation": page.rotation,
            "spans": len(spans), "lines": len(lines_txt), "fonts": len({sp["font"] for sp in spans}),
            "colon_lines": sum(1 for ln in lines_txt if ":" in ln),
            "image_coverage": round(covered, 2), "drawings": n_draw}
    if covered >= 0.5:
        info["kind"] = "scan" if len(text) < 25 else "scan_text"
    elif len(visible) < 25 and n_draw >= 30:
        info["kind"] = "vector"
    elif len(visible) >= 25 and bad / len(visible) > 0.3:
        info["kind"] = "garbled"
    else:
        info["kind"] = "text"
    return info


def ocr_available() -> str | None:
    """Return None if OCR can be used, else a short reason."""
    if find_tesseract():
        return None
    try:
        if not pymupdf.get_tessdata():
            return "Tesseract language data not found"
        return None
    except Exception as exc:  # Tesseract not installed
        return f"Tesseract OCR not found ({exc.__class__.__name__})"


def find_tesseract() -> str | None:
    import shutil
    exe = shutil.which("tesseract")
    if exe:
        return exe
    for cand in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                 "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract"):
        if Path(cand).exists():
            return cand
    return None


def _ocr_words_cli(page, lang: str, dpi: int):
    """OCR the whole rendered page with the tesseract program. This reads scans much better than
    PyMuPDF's built-in OCR, which works on the scan's separate image strips. Returns a rawdict-like
    structure (one char box per letter, spread evenly over each word's box), or None."""
    import subprocess, tempfile, csv, io
    exe = find_tesseract()
    if not exe:
        return None
    k = 72.0 / dpi
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "page.png"
        page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, annots=False).save(str(png))
        env = dict(__import__("os").environ)
        try:
            r = subprocess.run([exe, str(png), "stdout", "-l", lang, "--psm", "3",
                                "-c", "tessedit_create_tsv=1"],   # not the "tsv" config file: it can be missing
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env=env)
        except Exception:
            return None
        if r.returncode != 0 or not r.stdout:
            return None
    if not r.stdout.startswith("level\t"):   # not a word table: never treat it as "no text on this page"
        return None
    rows = csv.DictReader(io.StringIO(r.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    lines: dict = {}
    for row in rows:
        try:
            if int(row["level"]) != 5 or not (row["text"] or "").strip() or float(row["conf"]) < 0:
                continue
            key = (row["block_num"], row["par_num"], row["line_num"])
            l, t, w, h = (int(row[c]) * k for c in ("left", "top", "width", "height"))
        except (ValueError, KeyError, TypeError):
            continue
        lines.setdefault(key, []).append((l, t, w, h, row["text"].strip()))
    out_lines = []
    for words in lines.values():
        words.sort()
        spans_chars = []
        for wi, (l, t, w, h, text) in enumerate(words):
            # no space chars: page_lines() measures the gap between words (space, or a tab for a wide gap)
            cw = w / max(len(text), 1)
            for ci, c in enumerate(text):
                x0 = l + ci * cw
                spans_chars.append({"c": c, "bbox": (x0, t, x0 + cw, t + h), "origin": (x0, t + h * 0.82)})
        size = max(w[3] for w in words)
        out_lines.append({"spans": [{"size": size, "font": "ocr", "flags": 0, "color": 0, "chars": spans_chars}]})
    return {"blocks": [{"lines": out_lines}]}


def ocr_page(page, lang: str, dpi: int):
    return _ocr_words_cli(page, lang, dpi) or page.get_textpage_ocr(language=lang, dpi=dpi, full=True)


def ocr_text(page, lang: str, dpi: int) -> str:
    return textpage_text(page, ocr_page(page, lang, dpi))


def textpage_text(page, tp) -> str:
    if isinstance(tp, dict):
        return "\n".join("".join(c["c"] for sp in ln["spans"] for c in sp["chars"])
                         for b in tp["blocks"] for ln in b["lines"])
    return page.get_text("text", textpage=tp)


def process(in_path: Path, out_path: Path, rules: Rules, faker: Faker, keep_annots: bool,
            allow_scanned: bool, show_values: bool, ocr: dict, debug: bool = False,
            allow_unchanged: bool = False) -> dict:
    """ocr: {'enabled': bool, 'lang': 'eng', 'dpi': 300}"""
    doc = pymupdf.open(in_path)
    if doc.needs_pass:
        raise RuntimeError("PDF is password protected - unlock it first")
    report = {"file": in_path.name, "pages": doc.page_count, "scanned_pages": [], "ocr_pages": [], "ocr_empty": [],
              "scan_text_pages": [], "pages_with_images": 0, "ocr_problem": None,
              "replaced": {}, "detected_values": {}, "leak_check": None, "output": None,
              "outline_pages": [], "debug_pages": [], "form_fields": 0, "form_fields_matched": 0}

    ocr_reason = None if ocr["enabled"] else "OCR switched off (--no-ocr)"
    if ocr["enabled"]:
        ocr_reason = ocr_available()
    found = Findings()
    textpages = {}  # page number -> OCR text page
    for page in doc:
        info = page_info(page)
        kind = info["kind"]
        if debug:
            report["debug_pages"].append(info)
        if kind in ("vector", "garbled"):
            report["outline_pages"].append(page.number + 1)
        if kind in ("scan", "vector", "garbled"):
            if ocr_reason:
                report["scanned_pages"].append(page.number + 1)
                report["ocr_problem"] = ocr_reason
                continue
            # keep the page object alive: an OCR text page is only valid with its own page object
            textpages[page.number] = (page, ocr_page(page, ocr["lang"], ocr["dpi"]))
            report["ocr_pages"].append(page.number + 1)
            if not textpage_text(*textpages[page.number]).strip():
                report["ocr_empty"].append(page.number + 1)
        elif kind == "scan_text":
            report["scan_text_pages"].append(page.number + 1)
        elif page.get_images():
            report["pages_with_images"] += 1
        detect_on_lines(page_lines(page, textpages.get(page.number, (None, None))[1]), rules, found,
                        tables=page.number not in textpages)
    # metadata / form fields can also hold values with labels
    for page in doc:
        for w in page.widgets() or []:
            if not isinstance(w.field_value, str) or not w.field_value.strip():
                continue
            report["form_fields"] += 1
            cat = field_category(w.field_name or "", rules)
            if not cat:  # field named "Text1": use the printed label left of (or above) the box
                r = w.rect
                for area in (pymupdf.Rect(0, r.y0 - 2, r.x0, r.y1 + 2), pymupdf.Rect(r.x0 - 2, r.y0 - 2.5 * r.height, r.x1, r.y0)):
                    left = page.get_textbox(area).strip().splitlines()
                    if left:
                        hits = list(rules.label_re.finditer(left[-1]))
                        if hits:
                            cat = rules.labels[hits[-1].group(1).lower()]
                            break
            if cat:
                report["form_fields_matched"] += 1
                found.add(cat, clean_value(cat, w.field_value), rules)
            for key in rules.regex_anywhere:          # phones, emails ... typed into any field
                rcat, rx = REGEX_CATEGORIES[key]
                for m in rx.finditer(w.field_value):
                    found.add(rcat, m.group(0).strip(), rules)

    if report["scanned_pages"] and not allow_scanned:
        doc.close()
        report["output"] = "NOT WRITTEN (scanned pages found, see warning)"
        return report

    for (cat, _v), n in found.values.items():
        report["detected_values"][cat] = report["detected_values"].get(cat, 0) + 1
    if debug:
        report["debug_labels"] = dict(found.label_hits)
    pats = build_patterns(found, faker)
    counts = report["replaced"]

    for page in doc:
        if page.number + 1 in report["scanned_pages"]:
            continue
        page, tp = textpages.get(page.number, (page, None))
        is_image = page.number in textpages or (page.number + 1) in report["scan_text_pages"]
        anonymize_page(page, pats, faker, found, counts, tp, is_image,
                       outlines=(page.number + 1) in report["outline_pages"])
        for w in page.widgets() or []:
            if isinstance(w.field_value, str) and w.field_value:
                new = anonymize_string(w.field_value, pats, faker, found, counts)
                if new != w.field_value:
                    w.field_value = new
                    w.update()
        if not keep_annots:
            for a in list(page.annots() or []):
                page.delete_annot(a)

    # document-level places that can hide PHI
    doc.set_metadata({})
    try:
        doc.del_xml_metadata()
    except Exception:
        pass
    toc = doc.get_toc(simple=True)
    if toc:
        doc.set_toc([[lvl, anonymize_string(t, pats, faker, found, counts), pg] for lvl, t, pg in toc])
    for name in list(doc.embfile_names()):
        doc.embfile_del(name)

    if not counts and not allow_unchanged:
        # Nothing was replaced: the "anonymized" file would still contain everything.
        doc.close()
        report["output"] = "NOT WRITTEN (nothing was replaced - the file would be the same as the original)"
        return report
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path, garbage=4, deflate=True, clean=True)
    doc.close()
    report["output"] = str(out_path)
    ocr_check = [n - 1 for n in report["ocr_pages"] + report["scan_text_pages"]] if not ocr_reason else []
    report["leak_check"] = leak_check(out_path, found, ocr_check, ocr)

    if show_values:
        print("    real -> fake (shown because --show-values was used):")
        for (cat, v) in sorted(found.values):
            print(f"      [{cat}] {v!r} -> {faker.known(cat, v)!r}")
    return report


def leak_check(out_path: Path, found: Findings, ocr_pages=(), ocr=None) -> dict:
    """Re-read the OUTPUT and look for any original value. Returns counts only, no values.
    Scanned pages are OCR-ed again, so text that is only in the picture is checked too."""
    doc = pymupdf.open(out_path)
    text = "\n".join(page.get_text("text") for page in doc)
    for n in ocr_pages:
        pg = doc[n]
        text += "\n" + ocr_text(pg, ocr["lang"], ocr["dpi"])
    text += "\n" + " ".join(str(v) for v in (doc.metadata or {}).values() if v)
    text += "\n" + "\n".join(str(w.field_value) for pg in doc for w in (pg.widgets() or []) if w.field_value)
    doc.close()
    flat = " ".join(text.split())
    leaks = {}
    for (cat, value) in found.values:
        if len(value) < 3:
            continue
        rx = re.compile(r"(?<![\w])" + re.escape(" ".join(value.split())) + r"(?![\w])", re.IGNORECASE)
        if rx.search(flat):
            leaks[cat] = leaks.get(cat, 0) + 1
    for tok in found.name_tokens:
        if len(tok) >= 3 and re.search(r"(?<![\w])" + re.escape(tok) + r"(?![\w])", flat, re.IGNORECASE):
            leaks["name_part"] = leaks.get("name_part", 0) + 1
    return leaks


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def print_debug(rep: dict) -> None:
    """Structure only - no text, no values. Safe to paste into a support chat."""
    print("   --- DEBUG (structure only, no patient data) ---")
    print(f"   form fields with a value: {rep['form_fields']}, matched to a label: {rep['form_fields_matched']}")
    for n, p in enumerate(rep["debug_pages"], 1):
        print(f"   page {n}: kind={p['kind']} size={p['width']}x{p['height']} rotation={p['rotation']} "
              f"text_chars={p['chars']} unreadable_chars={p['unreadable_chars']} spans={p['spans']} "
              f"lines={p['lines']} fonts={p['fonts']} images={p['images']} "
              f"image_coverage={p['image_coverage']} drawings={p['drawings']} "
              f"lines_with_colon={p['colon_lines']}")
    hits = rep.get("debug_labels") or {}
    print(f"   known labels seen: {dict(sorted(hits.items())) if hits else 'NONE'}")
    print("   --- END DEBUG ---")


def collect_inputs(paths: list[str]) -> list[Path]:
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(x for x in p.rglob("*") if x.suffix.lower() == ".pdf")
        elif p.suffix.lower() == ".pdf":
            files.append(p)
        else:
            print(f"skip (not a PDF): {p}")
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Replace patient data in PDFs with obviously fake demo data (runs locally).")
    ap.add_argument("inputs", nargs="+", help="PDF files and/or folders with PDFs")
    ap.add_argument("-o", "--output-dir", required=True, help="where anonymized PDFs are written")
    ap.add_argument("--fake-data", default=str(HERE / "fake_data.json"), help="pools of fake values (JSON)")
    ap.add_argument("--rules", default=str(HERE / "rules.json"), help="labels and categories (JSON)")
    ap.add_argument("--categories", help="comma-separated list that overrides enabled_categories in rules.json")
    ap.add_argument("--all-dates", action="store_true", help="replace ALL dates, not only dates of birth")
    ap.add_argument("--seed", type=int, help="random seed; same seed + same input = same fake values")
    ap.add_argument("--variants", type=int, default=1, help="make N differently-faked copies of every input")
    ap.add_argument("--mapping-file", help="JSON file to load/save real->fake mapping so values stay the same "
                                           "across runs. CONTAINS REAL PATIENT DATA - keep it private.")
    ap.add_argument("--keep-annotations", action="store_true", help="do not delete comments/annotations")
    ap.add_argument("--allow-scanned", action="store_true",
                    help="write the output even when scanned pages could NOT be OCR-ed; those pages stay UNCHANGED")
    ap.add_argument("--no-ocr", action="store_true", help="do not OCR scanned pages (they are then reported, not changed)")
    ap.add_argument("--ocr-lang", default="eng", help="Tesseract language(s), e.g. eng or eng+spa (default: eng)")
    ap.add_argument("--ocr-dpi", type=int, default=300, help="resolution used for OCR (default: 300)")
    ap.add_argument("--debug", action="store_true",
                    help="print the structure of every page (text layer, fonts, images, labels found). "
                         "Never prints real values, so the output is safe to share.")
    ap.add_argument("--allow-unchanged", action="store_true",
                    help="write the output even when nothing was replaced (by default such files are NOT written)")
    ap.add_argument("--show-values", action="store_true",
                    help="print real -> fake values to the console (prints PHI! off by default)")
    args = ap.parse_args(argv)

    pools = json.loads(Path(args.fake_data).read_text(encoding="utf-8"))
    cats = [c.strip() for c in args.categories.split(",")] if args.categories else None
    rules = load_rules(Path(args.rules), cats, args.all_dates)
    files = collect_inputs(args.inputs)
    if not files:
        print("No PDF files found.")
        return 1

    mapping = None
    if args.mapping_file and Path(args.mapping_file).exists():
        mapping = json.loads(Path(args.mapping_file).read_text(encoding="utf-8"))
    out_dir = Path(args.output_dir)
    problems = 0
    summary = []  # (file name, status) for the table at the end

    for v in range(1, args.variants + 1):
        seed = None if args.seed is None else args.seed + v - 1
        faker = Faker(pools, seed, mapping if v == 1 else None)
        for f in files:
            suffix = "_anonymized" if args.variants == 1 else f"_demo{v:02d}"
            out = out_dir / f"{f.stem}{suffix}.pdf"
            # --debug hides file names too (they can contain patient names)
            label = f"file {files.index(f) + 1} of {len(files)}" if args.debug else f.name
            print(f"\n== {label}" if args.debug else f"\n== {f.name}  ->  {out.name}")
            try:
                rep = process(f, out, rules, faker, args.keep_annotations, args.allow_scanned, args.show_values,
                              {"enabled": not args.no_ocr, "lang": args.ocr_lang, "dpi": args.ocr_dpi},
                              debug=args.debug, allow_unchanged=args.allow_unchanged)
            except Exception as exc:  # keep going with other files
                problems += 1
                print(f"   ERROR: {exc.__class__.__name__}")
                summary.append((label, "ERROR - not written"))
                continue
            if args.debug:
                print_debug(rep)
            print(f"   pages: {rep['pages']}")
            print(f"   distinct values detected: {dict(sorted(rep['detected_values'].items())) or 'none'}")
            print(f"   replacements made:        {dict(sorted(rep['replaced'].items())) or 'none'}")
            if rep["ocr_pages"]:
                print(f"   scanned pages read with OCR: {rep['ocr_pages']}  (OCR can misread text - review carefully)")
            if rep["ocr_empty"]:
                problems += 1
                print(f"   WARNING: no text could be read on scanned pages {rep['ocr_empty']}. They are blank or "
                      f"unreadable and were NOT anonymized. Look at them before sharing.")
            if rep["scan_text_pages"]:
                print(f"   scanned pages with an existing text layer: {rep['scan_text_pages']}  "
                      f"(that layer was used; review the picture carefully)")
            if rep["scanned_pages"]:
                problems += 1
                print(f"   WARNING: scanned pages {rep['scanned_pages']} were NOT anonymized: {rep['ocr_problem']}. "
                      f"See README 'OCR for scanned PDFs'. Output: {rep['output']}")
            if rep["pages_with_images"]:
                print(f"   NOTE: {rep['pages_with_images']} page(s) contain images; images are NOT checked "
                      f"(logos, photos, signatures). Review them.")
            if rep["leak_check"] is None:
                pass
            elif rep["leak_check"]:
                problems += 1
                print(f"   LEAK CHECK: FAILED - original values still found in output: {rep['leak_check']}")
            else:
                print("   LEAK CHECK: OK (no detected original value remains in the output text)")
            total = sum(rep["replaced"].values())
            if rep["scanned_pages"]:
                status = f"NOT WRITTEN - {len(rep['scanned_pages'])} page(s) need OCR (Tesseract)"
            elif not total:
                problems += 1
                print("   WARNING: 0 REPLACEMENTS - NOTHING WAS CHANGED IN THIS FILE.")
                if args.allow_unchanged:
                    print("            The output is an UNCHANGED copy of the original (--allow-unchanged).")
                    status = "UNCHANGED COPY - 0 replacements"
                else:
                    print("            The output file was NOT written, because it would be the same as the original.")
                    status = "NOT WRITTEN - 0 replacements"
                print("            Run again with --debug and share that output (it has no patient data).")
            elif rep["leak_check"]:
                status = f"WRITTEN, {total} replacements - LEAK CHECK FAILED"
            elif rep["ocr_empty"]:
                status = f"WRITTEN, {total} replacements - LOOK AT PAGES {rep['ocr_empty']} (no text read)"
            else:
                status = f"WRITTEN, {total} replacements"
            summary.append((label, status))
        if v == 1 and args.mapping_file:
            Path(args.mapping_file).write_text(json.dumps(faker.map, indent=1, ensure_ascii=False), encoding="utf-8")
            print(f"\nMapping saved to {args.mapping_file}  (CONTAINS REAL PATIENT DATA - do not share)")

    if summary:
        w = max(len(n) for n, _ in summary)
        print("\nSUMMARY")
        for n, st in summary:
            print(f"   {n.ljust(w)}   {st}")
    print("\nREMINDER: automatic detection is not 100%. Open and review every output file before sharing it.")
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
