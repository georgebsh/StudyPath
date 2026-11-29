"""Courses: per-university settings, course field cleanup, degree progress numbers and catalog lookup."""
import html
import json
import re
from datetime import datetime, timedelta

import httpx

from .database import connect
from .i18n import T


# ============================================================================
# Universities
# ============================================================================
# Per-university settings.
#
# Every university works with calendar (.ics) import and manual entry. Universities
# with a public course catalog source also get automatic course lookup.

MOODLE_HELP = [
    "נכנסים ל-Moodle של האוניברסיטה ופותחים את <b>לוח השנה</b>.",
    "בוחרים <b>ייצוא לוח שנה</b> (Export calendar), מסמנים את כל האירועים ולוחצים ייצוא — יורד קובץ ‎.ics‎.",
    "אפשר גם לייצא מ-Google Calendar או מכל יומן אחר שבו מופיעים הקורסים.",
]

UNIVERSITIES = {
    "openu": {
        "name": "האוניברסיטה הפתוחה", "short": "הפתוחה",
        "code_re": r"(?<!\d)(\d{5})(?!\d)", "code_hint": "20441",
        "target_credits": 108, "target_advanced": 36, "pass_grade": 60, "has_advanced": True,
        "catalog": "openu", "catalog_url": "https://www.openu.ac.il/courses/{code}.htm",
        "import_help": [
            "נכנסים לשאילתא באתר האוניברסיטה הפתוחה.",
            "פותחים את <b>הלוח האישי / יומן</b> ובוחרים <b>ייצוא ליומן</b> (קובץ ‎.ics‎).",
            "אפשר גם לייצא את לוח השנה מאתרי הקורסים (Moodle).",
        ],
    },
    "technion": {
        "name": "הטכניון", "short": "הטכניון",
        "code_re": r"(?<!\d)(\d{8}|\d{6})(?!\d)", "code_hint": "02340114",
        "target_credits": 155, "target_advanced": 0, "pass_grade": 55, "has_advanced": False,
        "catalog": "technion", "catalog_url": "",
        "import_help": MOODLE_HELP,
    },
    "huji": {
        "name": "האוניברסיטה העברית", "short": "העברית",
        "code_re": r"(?<!\d)(\d{5})(?!\d)", "code_hint": "67101",
        "target_credits": 134, "target_advanced": 0, "pass_grade": 60, "has_advanced": False,
        "catalog": None, "catalog_url": "https://shnaton.huji.ac.il/",
        "import_help": MOODLE_HELP,
    },
    "tau": {
        "name": "אוניברסיטת תל אביב", "short": "ת״א",
        "code_re": r"(?<!\d)(\d{4}-\d{4}|\d{10})(?!\d)", "code_hint": "0368-2157",
        "target_credits": 120, "target_advanced": 0, "pass_grade": 60, "has_advanced": False,
        "catalog": None, "catalog_url": "https://www.ims.tau.ac.il/Tal/",
        "import_help": MOODLE_HELP,
    },
    "haifa": {
        "name": "אוניברסיטת חיפה", "short": "חיפה",
        "code_re": r"(?<!\d)(\d{3}\.\d{4}|\d{7})(?!\d)", "code_hint": "203.1101",
        "target_credits": 120, "target_advanced": 0, "pass_grade": 60, "has_advanced": False,
        "catalog": None, "catalog_url": "https://www.haifa.ac.il/",
        "import_help": MOODLE_HELP,
    },
    "bgu": {
        "name": "אוניברסיטת בן-גוריון", "short": "בן-גוריון",
        "code_re": r"(?<!\d)(\d{3}-\d-\d{4})(?!\d)", "code_hint": "201-1-9711",
        "target_credits": 160, "target_advanced": 0, "pass_grade": 56, "has_advanced": False,
        "catalog": None, "catalog_url": "https://bgu4u.bgu.ac.il/",
        "import_help": MOODLE_HELP,
    },
    "reichman": {
        "name": "אוניברסיטת רייכמן", "short": "רייכמן",
        "code_re": r"(?<!\d)(\d{4,6})(?!\d)", "code_hint": "3005",
        "target_credits": 120, "target_advanced": 0, "pass_grade": 60, "has_advanced": False,
        "catalog": None, "catalog_url": "https://www.runi.ac.il/",
        "import_help": MOODLE_HELP,
    },
    "other": {
        "name": "מוסד אחר", "short": "אחר",
        "code_re": r"(?<![\d-])(\d{4,10})(?![\d-])", "code_hint": "12345",
        "target_credits": 120, "target_advanced": 0, "pass_grade": 60, "has_advanced": False,
        "catalog": None, "catalog_url": "",
        "import_help": MOODLE_HELP,
    },
}

CODE_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]{1,19}$")


def university(key: str | None) -> dict:
    """Settings for one institution, with its name and import help in the current language."""
    info = UNIVERSITIES.get(key or "", UNIVERSITIES["other"])
    return {"key": key if key in UNIVERSITIES else "other", **info, "name": T(info["name"]), "short": T(info["short"]),
            "import_help": [T(step) for step in info["import_help"]]}


def normalize_code(uni: str, code: str) -> str:
    code = code.strip()
    if uni == "technion" and re.fullmatch(r"\d{6}", code):
        # old 6-digit numbers map to the 8-digit SAP format: 234114 -> 02340114
        return f"0{code[:3]}0{code[3:]}"
    return code


def public_list() -> list[dict]:
    return [{"key": k, "name": T(v["name"]), "has_catalog": bool(v["catalog"])} for k, v in UNIVERSITIES.items()]


# ============================================================================
# Course fields
# ============================================================================
# Tolerant input handling for course fields.
#
# Forms and pasted grade sheets send values in many shapes ('' for an empty grade, '4.5',
# a long official course name). These helpers turn them into clean values instead of
# rejecting the whole request.
#
# A finished course has one of three outcomes:
#   - graded:  a numeric grade (counts in the average)
#   - 'pass':  עבר בינרי — passed without a number (credits count, not in the average)
#   - 'exempt': פטור / זיכוי (credits count, not in the average)

RESULTS = ("", "pass", "exempt")
STATUSES = ("planned", "current", "done")


def clean_grade(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"\d{1,3}(\.\d+)?", value):
            return None  # '', 'עבר', '—' ...
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        return None
    return min(100, max(0, number))


def clean_credits(value):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return min(30.0, max(0.0, number))


def clean_text(value, limit: int):
    if value is None:
        return None
    return re.sub(r"\s+", " ", str(value)).strip()[:limit]


def clean_result(value):
    value = (value or "").strip() if isinstance(value, str) else ""
    return value if value in RESULTS else ""


def clean_status(value, default="done"):
    return value if value in STATUSES else default


def settle(status: str, grade, result: str) -> tuple[str, int | None, str]:
    """Keep the three fields consistent: only finished courses have a grade or a result,
    and a pass / exemption has no numeric grade."""
    if result in ("pass", "exempt"):
        return "done", None, result
    if status != "done":
        return status, None, ""
    return status, grade, ""


# ============================================================================
# Degree progress
# ============================================================================
# Degree progress numbers.

def advanced_credits(course: dict) -> float:
    """'מתקדמת' -> all credits; 'רגילה + 2 ברמה מתקדמת' -> 2."""
    level = course.get("level") or ""
    if "מתקדמת" not in level and "advanced" not in level.lower():  # Hebrew catalog text or English
        return 0
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ברמה מתקדמת|advanced)", level, re.I)
    return float(m.group(1)) if m else course["credits"]


def degree_stats(user: dict, courses: list[dict]) -> dict:
    uni = university(user.get("university"))
    done = [c for c in courses if c["status"] == "done" and (c["grade"] is None or c["grade"] >= uni["pass_grade"])]
    graded = [c for c in done if c["grade"] is not None and c["credits"]]
    credits_done = sum(c["credits"] for c in done)
    advanced_done = sum(advanced_credits(c) for c in done)
    weight = sum(c["credits"] for c in graded)
    average = round(sum(c["grade"] * c["credits"] for c in graded) / weight, 1) if weight else None
    current = sum(c["credits"] for c in courses if c["status"] == "current")
    planned = sum(c["credits"] for c in courses if c["status"] == "planned")
    target = user["target_credits"] or 1
    return {
        "credits_done": _n(credits_done),
        "credits_current": _n(current),
        "credits_planned": _n(planned),
        "credits_left": _n(max(0, target - credits_done)),
        "target_credits": user["target_credits"],
        "advanced_done": _n(advanced_done),
        "target_advanced": user["target_advanced"],
        "average": average,
        "percent": min(100, round(credits_done / target * 100)),
        "percent_with_current": min(100, round((credits_done + current) / target * 100)),
        "courses_done": len(done),
        "has_advanced": uni["has_advanced"] or user["target_advanced"] > 0,
        "pass_grade": uni["pass_grade"],
    }


def _n(x: float):
    return int(x) if float(x).is_integer() else round(x, 1)


# ============================================================================
# Course catalog
# ============================================================================
# Course details from the public Open University course catalog.
#
# Pages live at https://www.openu.ac.il/courses/<number>.htm (windows-1255).
# Results are cached in SQLite for 30 days so we stay polite to the site.

CATALOG_URL = "https://www.openu.ac.il/courses/{number}.htm"
CACHE_DAYS = 30
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StudyPathPlanner/1.0)"}


def _text(fragment: str) -> str:
    fragment = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", " ", fragment, flags=re.S)
    fragment = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", fragment, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    text = re.sub(r"[‎‏‪-‮﻿]", "", text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def _tidy(text: str) -> str:
    """Rejoin words split by inline links: 'ב אנגלית .' -> 'באנגלית.'"""
    text = re.sub(r"(?:(?<=\s)|^)([בלמהוכש])\s+(?=[֐-׿\w])", r"\1", text)
    text = re.sub(r"\s+([.,:;)])", r"\1", text)
    text = re.sub(r"\(\s+", "(", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def parse_course_page(number: str, page: str) -> dict | None:
    body = _text(page)
    m_title = re.search(rf"(?m)^{number}\s+([^\n]+)$", body) or re.search(rf"{number}\s+([^\n]+)", body)
    if not m_title:
        return None
    name = m_title.group(1).strip()
    m_cred = re.search(r"(\d+(?:\.\d+)?)\s*נקודות זכות(?:\s*ברמה\s*([^\n]+?))?\s*(?:\n|$)", body)
    credits = float(m_cred.group(1)) if m_cred else 0.0
    level = (m_cred.group(2) or "").strip() if m_cred else ""
    m_field = re.search(r"שיוך:\s*\n?\s*([^\n]+)", body)
    m_prior = re.search(r"(ידע (?:מוקדם|קודם)[^\n]*(?:\n[^\n]{1,40}){0,6}?\.)", body)
    prior = _tidy(re.sub(r"\s*\n\s*", " ", m_prior.group(1))) if m_prior else ""
    prior = re.sub(r"\s*\[\d+\]", "", prior)
    m_new = re.search(r"תיאור הקורס(?: ומטרותיו)?\n", body)
    if m_new:  # newer academic.openu.ac.il layout
        lines = []
        for line in body[m_new.end():].split("\n"):
            if len(line) < 45 and lines:
                break
            lines.append(line)
        desc = _tidy(" ".join(lines))
    else:  # classic .htm layout
        start = m_field.end() if m_field else 0
        m_end = re.search(r"\n(?:חומר הלימוד|נושאי הקורס)", body[start:])
        segment = body[start:start + m_end.start()] if m_end else body[start:start + 3000]
        skip = ("פיתוח הקורס", "עדכון הקורס", "יועצ", "ידע ", "כתיבה", "עריכה")
        desc = _tidy(" ".join(line for line in segment.split("\n")
                              if len(line) > 60 and not line.strip().startswith(skip)))
    if prior and desc.startswith(prior):
        desc = desc[len(prior):].strip()
    desc = desc[:1200]
    return {
        "number": number,
        "name": name[:120],
        "credits": credits,
        "level": level,
        "field": m_field.group(1).strip() if m_field else "",
        "prior_knowledge": prior[:400],
        "description": desc,
    }


def _cached(key: str, max_age_days: int = CACHE_DAYS) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM catalog WHERE number = ?", (key,)).fetchone()
    if not row:
        return None
    info = dict(row)
    info["number"] = key.split(":", 1)[1]
    info["exams"] = json.loads(info.get("exams") or "[]")
    info["fresh"] = datetime.fromisoformat(row["fetched_at"]) > datetime.now() - timedelta(days=max_age_days)
    return info


def _store(uni: str, info: dict) -> dict:
    info = {**info, "fetched_at": datetime.now().isoformat(timespec="seconds")}
    with connect() as con:
        con.execute(
            """INSERT OR REPLACE INTO catalog
               (number, name, credits, level, field, prior_knowledge, description, exams, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (f"{uni}:{info['number']}", info["name"], info["credits"], info.get("level", ""), info.get("field", ""),
             info.get("prior_knowledge", ""), info.get("description", ""),
             json.dumps(info.get("exams", []), ensure_ascii=False), info["fetched_at"]))
    return info


async def lookup(uni: str, code: str) -> dict | None:
    """Course details for a university course code, or None when unknown / unsupported."""
    fetcher = {"openu": _openu, "technion": _technion}.get(uni)
    if not fetcher:
        return None
    cached = _cached(f"{uni}:{code}", 1 if uni == "technion" else CACHE_DAYS)
    if cached and cached["fresh"]:
        return cached
    try:
        info = await fetcher(code)
    except (httpx.HTTPError, ValueError):
        info = None
    if not info:
        return cached
    return _store(uni, info)


# ------------------------------------------------------------------ Open University
async def _openu(number: str) -> dict | None:
    if not re.fullmatch(r"\d{5}", number):
        return None
    async with httpx.AsyncClient(timeout=10, headers=HEADERS, follow_redirects=True) as client:
        resp = await client.get(CATALOG_URL.format(number=number))
    if resp.status_code != 200:
        return None
    charset = (resp.charset_encoding or "windows-1255").lower()
    page = resp.content.decode(charset, errors="replace")
    m_title = re.search(r"<title>(.*?)</title>", page, flags=re.S | re.I)
    if not m_title or number not in m_title.group(1) or "/courses/" not in str(resp.url).lower():
        return None  # redirected to a non-course page: unknown course
    return parse_course_page(number, page)


# ------------------------------------------------------------------ Technion
# Public data published by the technion-sap-info-fetcher project (updated from the Technion SAP system).
TECHNION_BASE = "https://raw.githubusercontent.com/michael-maltsev/technion-sap-info-fetcher/gh-pages/"
_technion_index: dict = {"loaded_at": None, "courses": {}}


async def _technion_load() -> dict:
    if _technion_index["loaded_at"] and datetime.now() - _technion_index["loaded_at"] < timedelta(hours=12):
        return _technion_index["courses"]
    courses: dict = {}
    async with httpx.AsyncClient(timeout=30, headers=HEADERS) as client:
        semesters = (await client.get(TECHNION_BASE + "last_semesters.json")).json()
        # oldest first, so the newest semester's data wins
        for sem in sorted(semesters, key=lambda s: s["start"]):
            resp = await client.get(TECHNION_BASE + f"courses_{sem['year']}_{sem['semester']}.json")
            if resp.status_code != 200:
                continue
            for c in resp.json():
                g = c.get("general", {})
                if g.get("מספר מקצוע"):
                    courses[g["מספר מקצוע"]] = g
    if courses:
        _technion_index.update(loaded_at=datetime.now(), courses=courses)
    return courses


def _technion_date(value: str) -> str | None:
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})", value or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


async def _technion(code: str) -> dict | None:
    if not re.fullmatch(r"\d{8}", code):
        return None
    g = (await _technion_load()).get(code)
    if not g:
        return None
    exams = []
    for label in ("מועד א", "מועד ב"):
        d = _technion_date(g.get(label, ""))
        if d:
            exams.append({"label": label, "date": d})
    try:
        credits = float(g.get("נקודות") or 0)
    except ValueError:
        credits = 0.0
    prereq = g.get("מקצועות קדם", "")
    return {
        "number": code,
        "name": g.get("שם מקצוע", f"קורס {code}"),
        "credits": credits,
        "level": "",
        "field": g.get("פקולטה", ""),
        "prior_knowledge": f"מקצועות קדם: {prereq}" if prereq else "",
        "description": (g.get("סילבוס") or "")[:1200],
        "exams": exams,
    }
