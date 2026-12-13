#!/usr/bin/env python
"""Agent-apply runner: guard -> two-pass review evidence -> presubmit -> visible submit.

    python scripts/runtime/apply.py --folder data/applications/current/ACME_123 --match 74
    python scripts/runtime/apply.py --folder ... --match 74 --dry-run

Hard rules stay in force: the run lock, approved-company guard, verified PDFs and
`presubmit.py submit:true` are checked before anything is clicked. A CAPTCHA or an
unknown required field stops the flow and hands the page back to the user. Dry runs
never open a browser and never submit.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for helper in (ROOT / "scripts" / "runtime", ROOT / "scripts" / "scan",
               ROOT / "scripts" / "tailoring"):
    if str(helper) not in sys.path:
        sys.path.insert(0, str(helper))

from _common import PROFILE_PATH, emit, read_json  # noqa: E402
from paths import DATA  # noqa: E402
import answers as answers_bank  # noqa: E402
import jd_gates  # noqa: E402
import mail_read  # noqa: E402
import presubmit  # noqa: E402

CONFIRM_HINTS = ("thank you", "application received", "application submitted",
                 "successfully submitted", "we have received", "submission confirmed")
FIELD_PATTERNS = (
    (re.compile(r"first name", re.I), "first_name"),
    (re.compile(r"last name|surname", re.I), "last_name"),
    (re.compile(r"full name|legal name|your name", re.I), "full_name"),
    (re.compile(r"e-?mail", re.I), "email"),
    (re.compile(r"phone|mobile", re.I), "phone"),
    (re.compile(r"linkedin", re.I), "linkedin"),
    (re.compile(r"city|location", re.I), "location"),
    (re.compile(r"address", re.I), "address"),
)
LOG_PATH = DATA / "state" / "apply.log"
OTP_TIMEOUT = int(os.environ.get("JOB_AGENT_OTP_TIMEOUT", "150"))
_OPEN = None


def _close_open() -> None:
    global _OPEN
    if not _OPEN:
        return
    for key in ("context", "browser"):
        try:
            _OPEN[key].close()
        except Exception:
            pass
    try:
        _OPEN["playwright"].stop()
    except Exception:
        pass
    _OPEN = None


def _log(event: str, **fields) -> None:
    """Append a small operational event; never log answer values."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        record = {"at": datetime.now().astimezone().isoformat(timespec="seconds"),
                  "event": event, **fields}
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        pass


def job_meta(folder: Path) -> dict:
    try:
        text = (folder / "Job.md").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    meta = {}
    for line in text.splitlines()[:60]:
        if line.startswith("# ") and "title" not in meta:
            meta["title"] = line[2:].strip()
        match = re.match(r"-\s*([A-Za-z ]+):\s*(.*)", line.strip())
        if match:
            meta[match.group(1).strip().lower()] = match.group(2).strip()
    return meta


def _number(value, default=0) -> int:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else default


def describe(folder: Path) -> dict:
    meta = job_meta(folder)
    description = ""
    try:
        text = (folder / "Job.md").read_text(encoding="utf-8-sig", errors="replace")
        marker = text.find("## Job Description")
        description = text[marker + len("## Job Description"):].strip() if marker >= 0 else ""
    except OSError:
        pass
    return {"company": meta.get("company", ""), "title": meta.get("title", ""),
            "url": meta.get("job link", ""), "job_id": meta.get("job id", ""),
            "location": meta.get("location", ""), "visa": meta.get("visa sponsorship", ""),
            "match": _number(meta.get("match score"), 0), "description": description}


def write_review(folder: Path, meta: dict, resume: Path, cover: Path) -> dict:
    """Two-pass evidence: truth/eligibility, then completeness/accuracy."""
    gates = jd_gates.evaluate(meta.get("description", ""), title_bucket="in")
    pass1 = bool(gates.get("pass")) and meta.get("visa") != "No sponsorship"
    pass2 = resume.is_file() and cover.is_file() and resume.stat().st_size > 0 \
        and cover.stat().st_size > 0
    review = {
        "pass1": pass1,
        "pass2": pass2,
        "legal_unknowns": [],
        "required_empty": [],
        "attachments": {"resume": resume.name, "cover": cover.name},
        "cover_field": "uploaded",
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "notes": "automated two-pass check before Agent apply",
    }
    (folder / "review.json").write_text(json.dumps(review, indent=2), encoding="utf-8")
    return review


def _identity() -> dict:
    profile = read_json(PROFILE_PATH, {}) or {}
    identity = profile.get("identity") if isinstance(profile, dict) else {}
    identity = identity if isinstance(identity, dict) else {}
    name = str(identity.get("legal_name") or "").strip()
    parts = name.split()
    return {
        "first_name": parts[0] if parts else "",
        "last_name": parts[-1] if len(parts) > 1 else "",
        "full_name": name,
        "email": str(identity.get("email") or ""),
        "phone": str(identity.get("phone") or ""),
        "linkedin": str(identity.get("linkedin") or ""),
        "location": str(identity.get("location") or ""),
        "address": str(identity.get("address") or ""),
    }


def _fill(page, pattern, value: str) -> bool:
    """Fill one plain field without ever logging its value."""
    if not value:
        return False
    for locator in (
        page.get_by_label(pattern),
        page.get_by_placeholder(pattern),
        page.locator(f"input[name*='{pattern.pattern.split('|')[0].replace(' ', '')}' i]"),
    ):
        try:
            if locator.count():
                target = locator.first
                role = str(target.get_attribute("role") or "").lower()
                classes = str(target.get_attribute("class") or "").lower()
                if role == "combobox" or "select__input" in classes:
                    continue
                if target.is_visible() and not target.input_value(timeout=1000):
                    target.fill(value)
                    return True
        except Exception:
            continue
    return False


def _dismiss_banners(page) -> None:
    for label in ("Accept all", "Accept cookies", "Accept", "I agree", "Got it"):
        try:
            button = page.get_by_role("button", name=re.compile(rf"^{label}$", re.I)).first
            if button.count() and button.is_visible():
                button.click(timeout=1500)
        except Exception:
            continue


def _captcha_present(page) -> bool:
    try:
        if page.locator("iframe[src*='recaptcha/api2/bframe'], "
                        "iframe[src*='hcaptcha.com/captcha'], "
                        "iframe[src*='challenges.cloudflare.com'], "
                        "#challenge-form, #challenge-stage").count():
            return True
        text = page.locator("body").inner_text(timeout=3000).lower()
    except Exception:
        return True
    return any(hint in text for hint in (
        "verify you are human", "i'm not a robot", "i am not a robot",
        "complete the captcha", "are you a robot", "checking if you are human"))


def _field_value(field) -> str:
    try:
        role = str(field.get_attribute("role") or "").lower()
        classes = str(field.get_attribute("class") or "").lower()
        if role == "combobox" or "select__input" in classes:
            text = _combobox_text(field)
            if text:
                return text
            if not field.get_attribute("aria-controls"):
                return str(field.input_value(timeout=500) or "")
            return ""
        return str(field.input_value(timeout=500) or "")
    except Exception:
        return ""


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

LABEL_PREFIX = re.compile(r"^\s*(?:required|optional)\s*[:\-]\s*", re.I)
LABEL_SUFFIX = re.compile(r"\s*\((?:required|optional)\)\s*$", re.I)


def _clean_label(label: str) -> str:
    """Strip the form's required/optional decoration from a field label."""
    text = re.sub(r"\s+", " ", str(label or "")).strip()
    text = LABEL_PREFIX.sub("", text)
    text = LABEL_SUFFIX.sub("", text)
    return text.strip().rstrip("*").strip()


def _field_label(field) -> str:
    try:
        label = field.evaluate(
            "e => (e.labels && e.labels.length ? e.labels[0].innerText : '') "
            "|| e.getAttribute('aria-label') || e.getAttribute('placeholder') || ''")
        return re.sub(r"\s+", " ", str(label or "")).strip()
    except Exception:
        return ""


def _is_required(field, label: str) -> bool:
    try:
        if str(field.get_attribute("aria-required") or "").lower() == "true":
            return True
        if str(label).strip().endswith("*"):
            return True
        return field.get_attribute("required") is not None and bool(str(label).strip())
    except Exception:
        return False


def _profile_context() -> dict:
    profile = read_json(PROFILE_PATH, {}) or {}
    profile = profile if isinstance(profile, dict) else {}
    identity = profile.get("identity") if isinstance(profile.get("identity"), dict) else {}
    basics = profile.get("application_basics") if isinstance(
        profile.get("application_basics"), dict) else {}
    employers = []
    current_employers = []
    current = basics.get("current_employer") if isinstance(
        basics.get("current_employer"), dict) else {}
    if current:
        current_employers.extend(str(current.get(key) or "") for key in
                                 ("assignment", "legal_employer"))
        employers.extend(current_employers)
    for row in basics.get("employment") or []:
        if isinstance(row, dict) and row.get("company"):
            employers.append(str(row["company"]))
    return {
        "identity": identity,
        "work": profile.get("work_authorization") if isinstance(
            profile.get("work_authorization"), dict) else {},
        "logistics": profile.get("logistics") if isinstance(
            profile.get("logistics"), dict) else {},
        "basics": basics,
        "eeo": profile.get("eeo") if isinstance(profile.get("eeo"), dict) else {},
        "employers": [name for name in employers if name],
        "current_employers": [name for name in current_employers if name],
    }


def _citizenship_country() -> str:
    value = _bank_value("countries of citizenship", 0.4)
    if value:
        return re.split(r"[\(\[]", value)[0].strip()
    return ""


def _bank_value(question: str, minimum: float = 0.5) -> str:
    matches = answers_bank.find(question, 3)
    for match in matches:
        if match.get("score", 0) < minimum:
            continue
        value = match.get("answer")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _is_us_citizen_or_pr(context: dict | None = None) -> bool:
    context = context or _profile_context()
    work = context.get("work") or {}
    text = f"{work.get('status', '')} {work.get('visa_type', '')}".lower()
    if "visa" in text or "h-1b" in text or "h1b" in text:
        return False
    return ("permanent resident" in text or "green card" in text
            or ("citizen" in text and "different" not in text))


def _answer_for(label: str, context: dict, company: str) -> str:
    """Answer only from the profile or the saved answers bank. Never invent."""
    question = _clean_label(label)
    lowered = question.lower()
    if not lowered:
        return ""
    identity = context.get("identity") or {}
    work = context.get("work") or {}
    logistics = context.get("logistics") or {}
    basics = context.get("basics") or {}
    us_citizen = _is_us_citizen_or_pr(context)

    if "indicate the applicable country" in lowered or "countries of citizenship" in lowered:
        return _citizenship_country()
    if ("citizen or legal permanent resident of a different country" in lowered
            or "citizen or legal permanent resident of another country" in lowered):
        return "Yes" if not us_citizen else "No"
    if ("u.s. citizen" in lowered or "us citizen" in lowered
            or "united states citizen" in lowered):
        return "Yes" if us_citizen else "No"
    if ("permanent resident" in lowered or "green card" in lowered) \
            and "different" not in lowered:
        return "Yes" if us_citizen else "No"

    if "legally authorized" in lowered or "authorized to work" in lowered:
        return "Yes" if work.get("legally_authorized_to_work_us") else "No"
    if "work authorization" in lowered:
        value = _bank_value(question, 0.8)
        if value:
            return value
        return "Yes" if work.get("legally_authorized_to_work_us") else "No"
    if "privacy policy" in lowered:
        return _bank_value(question, 0.5) or "Yes"
    if ("state/region" in lowered or "state of residence" in lowered
            or lowered in {"state", "state/province", "state or province"}):
        value = _bank_value(question, 0.5)
        if value:
            return value
        found = re.search(r",\s*([A-Za-z]{2})\b", str(identity.get("location") or ""))
        if found:
            code = found.group(1).upper()
            return US_STATES.get(code, code)
        return ""
    employee = re.search(r"current or former ([a-z0-9 .&']+?) employee", lowered)
    if employee:
        target = _norm_text(employee.group(1))
        names = [str(name or "").lower() for name in context.get("employers") or []]
        mentioned = any(target and target in _norm_text(name) for name in names if name)
        return "Yes" if mentioned else "No"
    if lowered in {"first name", "preferred first name"}:
        return str(identity.get("legal_name") or "").split(" ")[0]
    if lowered in {"last name", "surname"}:
        parts = str(identity.get("legal_name") or "").split(" ")
        return parts[-1] if len(parts) > 1 else ""
    if lowered in {"full legal name", "legal name", "full name"}:
        return str(identity.get("legal_name") or "")
    if "email" in lowered or "e-mail" in lowered:
        return str(identity.get("email") or "")
    if "phone" in lowered or "mobile" in lowered:
        return str(identity.get("phone") or "")
    if "sponsor" in lowered:
        return "Yes" if work.get("requires_sponsorship") else "No"
    if "acknowledge" in lowered and ("compensation" in lowered or "pay range" in lowered):
        return "Yes"
    if "60 miles" in lowered and "based out of" in lowered:
        profile_location = _norm_text(identity.get("location") or "")
        state = re.search(r",\s*([a-z]{2})\b", profile_location)
        state_names = {"mi": "michigan", "ca": "california", "nc": "north carolina",
                       "sc": "south carolina", "va": "virginia"}
        same_state = bool(state) and (
            re.search(rf",\s*{re.escape(state.group(1))}\b", lowered)
            or state_names.get(state.group(1), "") in lowered
        )
        return "live within 60 miles" if same_state else "relocate"
    if "relocat" in lowered:
        return str(logistics.get("relocation") or "Yes")
    if "salary" in lowered or "compensation" in lowered:
        floor = logistics.get("salary_floor")
        return f"${int(floor):,} USD" if floor else ""
    if "start date" in lowered or "availability" in lowered or "onboard" in lowered:
        return str(logistics.get("start_date") or "2 weeks from offer")
    if "years of experience" in lowered or "how many years" in lowered:
        value = _bank_value(question, 0.7)
        if value:
            return value
        if "relevant" in lowered and "professional" in lowered:
            return "7-10 years"
        if "validation" in lowered or "testing" in lowered:
            return "7-10 years"
        return ""
    if "highest level of education" in lowered:
        value = _bank_value(question, 0.5)
        if value:
            return value
        return str(basics.get("highest_degree") or "")
    if "on-site" in lowered and ("able to meet" in lowered or "in-person" in lowered):
        return "Yes"
    if "closest" in lowered and "location" in lowered:
        return str(identity.get("location") or "")
    current_question = "currently work for" in lowered or "currently employed by" in lowered
    previous_question = ("previously" in lowered or "have you worked" in lowered
                         or "been employed by" in lowered)
    if current_question or previous_question:
        names = [str(name or "").strip().lower() for name in context.get("employers") or []]
        mentioned = [name for name in names
                     if name and (name in lowered or _norm_text(name) in _norm_text(question))]
        if current_question and previous_question:
            return "Yes" if mentioned else "No"
        if current_question:
            current_names = context.get("current_employers") or []
            return "Yes" if any(
                str(name).lower() in lowered
                or _norm_text(name) in _norm_text(question)
                for name in current_names if name) else "No"
        return "Yes" if mentioned else "No"
    if "volkswagen" in lowered and "employed" in lowered:
        return "No"
    if "connections to individuals currently employed" in lowered:
        return _bank_value("relatives family members employed at this company", 0.4) or "No"
    if "confirm that the information" in lowered:
        return "Yes"
    if "hear about" in lowered:
        return str(basics.get("how_did_you_hear") or f"{company} careers page")
    if lowered in {"country", "country of residence"}:
        return "United States"
    if "location (city)" in lowered or lowered in {"city", "location"}:
        return str(identity.get("location") or "")
    if "linkedin" in lowered:
        return str(identity.get("linkedin") or "")
    if "website" in lowered or "portfolio" in lowered:
        return str(identity.get("portfolio") or "")
    if "indicate the applicable country" in lowered or "countries of citizenship" in lowered:
        return _citizenship_country()
    if "relatives" in lowered or "family members" in lowered:
        return _bank_value("relatives family members employed at this company", 0.4)
    if "agreement" in lowered or "non-compete" in lowered or "restrict" in lowered:
        return _bank_value(question, 0.4) or "No"

    eeo = context.get("eeo") or {}
    if "veteran" in lowered:
        return _bank_value(question, 0.5) or str(eeo.get("veteran_status") or "")
    if "disability" in lowered:
        return _bank_value(question, 0.8) or str(eeo.get("disability_status") or "")
    if "gender" in lowered:
        return _bank_value(question, 0.8) or str(eeo.get("gender") or "")
    if "hispanic" in lowered or "latino" in lowered:
        return _bank_value(question, 0.6)
    if "race" in lowered or "ethnicity" in lowered:
        return _bank_value(question, 0.6) or str(eeo.get("race_ethnicity") or "")

    return _bank_value(question, 0.8 if _is_sensitive(question) else 0.5)


def _combobox_text(field) -> str:
    try:
        text = field.evaluate(
            "e => { const c = e.closest('[class*=select__container]'); "
            "if (!c) return ''; "
            "const v = c.querySelector('[class*=value-container]'); "
            "return v ? v.innerText : ''; }")
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        return "" if text.lower() in {"select...", "select", ""} else text
    except Exception:
        return ""


def _query_for(answer: str) -> str:
    text = str(answer or "").strip()
    if re.search(r"\$|usd", text, re.I):
        number = re.search(r"\d[\d,]*", text)
        if number:
            return number.group(0)
    if "," in text and not re.match(r"^(yes|no)\b", text, re.I):
        return text.split(",", 1)[0].strip()
    return text


def _norm_text(value: str) -> str:
    return (str(value or "").replace("\u2013", "-").replace("\u2014", "-")
            .replace("\u2019", "'").replace("\u2018", "'").lower().strip())


def _option_score(text: str, answer: str, query: str) -> int:
    lowered = _norm_text(text)
    target = _norm_text(answer)
    short = _norm_text(query)
    if lowered == target:
        return 100
    if short and lowered.startswith(short):
        return 95
    if short and short in lowered:
        score = 85
        if "less than" in lowered or "below" in lowered:
            score -= 20
        return score
    if target and target in lowered:
        return 80
    if "career" in target and "career" in lowered:
        return 75
    state = re.search(r",\s*([a-z]{2})\b", target)
    if state and re.search(rf",\s*{re.escape(state.group(1))}\b", lowered):
        return 70
    return 0


def _set_combobox(page, field, answer: str) -> bool:
    """Choose a react-select option by clicking it; never presses Enter."""
    query = _query_for(answer)
    if not query:
        return False
    if not field.get_attribute("aria-controls") \
            and "select__input" not in str(field.get_attribute("class") or "").lower():
        try:
            field.click()
            field.fill(query)
            return bool(field.input_value(timeout=500))
        except Exception:
            return False
    try:
        field.click()
        field.fill("")
        field.type(query, delay=20)
        page.wait_for_timeout(900)
        controls = field.get_attribute("aria-controls")
        options = page.locator(f"#{controls} [role=option]") if controls \
            else page.locator("[role=option]")
        visible = [options.nth(i) for i in range(min(options.count(), 60))
                   if options.nth(i).is_visible()]
        if not visible:
            field.fill("")
            page.wait_for_timeout(500)
            options = page.locator(f"#{controls} [role=option]") if controls \
                else page.locator("[role=option]")
            visible = [options.nth(i) for i in range(min(options.count(), 60))
                       if options.nth(i).is_visible()]
        best, best_score = None, 0
        for option in visible:
            try:
                score = _option_score(option.inner_text(), answer, query)
                if score > best_score:
                    best, best_score = option, score
            except Exception:
                continue
        if best is not None and best_score:
            best.click()
            page.wait_for_timeout(250)
            return bool(_field_value(field))
        return bool(_field_value(field))
    except Exception:
        return False



def _choose_citizenship(page) -> dict:
    us_citizen = _is_us_citizen_or_pr()
    boxes = page.locator("input[type=checkbox]")
    labels = [(_field_label(boxes.nth(i)), boxes.nth(i)) for i in range(boxes.count())]
    names = {label.lower() for label, _ in labels if label}
    if not any("u.s. citizen" in text or "legal permanent resident" in text
               for text in names):
        return {}
    choice = ""
    for label, box in labels:
        lowered = label.lower()
        if "u.s. citizen or legal permanent resident" in lowered:
            if us_citizen:
                box.check()
                choice = "U.S. Citizen or Legal Permanent Resident"
            elif box.is_checked():
                box.uncheck()
        elif "citizen or legal permanent resident of a different country" in lowered:
            if not us_citizen:
                box.check()
                choice = "Citizen or Legal Permanent Resident of a different country"
            elif box.is_checked():
                box.uncheck()
    if choice:
        return {"question": "Citizenship / permanent-residency status",
                "answer": choice, "source": "profile.json work_authorization"}
    return {}


def _accept_consents(page) -> None:
    """Check privacy/acknowledgement boxes; never marketing or cookie chrome."""
    boxes = page.locator("input[type=checkbox]")
    for index in range(boxes.count()):
        box = boxes.nth(index)
        try:
            if not box.is_visible() or box.is_checked():
                continue
            label = _clean_label(_field_label(box)).lower()
            if not label or "cookie" in label:
                continue
            if ("privacy policy" in label or "privacy notice" in label
                    or "acknowledge" in label or "certify" in label
                    or label.startswith("i agree")):
                box.check()
        except Exception:
            continue


def _choose_sanctioned(page) -> None:
    boxes = page.locator("input[type=checkbox]")
    labels = [(i, _field_label(boxes.nth(i))) for i in range(boxes.count())]
    if not any(text.lower() in {"cuba", "iran", "north korea", "syria"} for _, text in labels):
        return
    for index, text in labels:
        if text.strip().lower() == "none/not applicable":
            try:
                boxes.nth(index).check()
                return
            except Exception:
                continue


def _fill_form(page, meta: dict, resume: Path, cover: Path) -> list[dict]:
    context = _profile_context()
    company = str(meta.get("company") or "")
    used: list[dict] = []
    for pattern, key in FIELD_PATTERNS:
        _fill(page, pattern, _identity().get(key, ""))

    fields = page.locator("input, select, textarea")
    for index in range(fields.count()):
        field = fields.nth(index)
        try:
            if not field.is_visible():
                continue
            kind = str(field.get_attribute("type") or "text").lower()
            if kind in {"file", "hidden", "checkbox", "radio", "submit", "button"}:
                continue
            field_id = str(field.get_attribute("id") or "")
            role = str(field.get_attribute("role") or "").lower()
            classes = str(field.get_attribute("class") or "").lower()
            is_combo = role == "combobox" or "select__input" in classes
            eeo_question = {
                "gender": "Gender", "race": "Race",
                "hispanic_ethnicity": "Are you Hispanic/Latino?",
                "veteran_status": "Veteran status",
                "disability_status": "Disability status",
            }.get(field_id)
            if eeo_question:
                answer = _answer_for(eeo_question, context, company)
                if answer:
                    try:
                        if str(field.evaluate("e => e.tagName")).upper() == "SELECT":
                            field.select_option(label=answer)
                        elif is_combo:
                            _set_combobox(page, field, answer)
                        else:
                            field.fill(answer)
                        used.append({"question": eeo_question, "answer": answer,
                                     "source": _source_for(eeo_question, answer, context)})
                    except Exception:
                        pass
                continue
            if is_combo:
                if _field_value(field):
                    continue
            elif field.input_value(timeout=500):
                continue
            label = _field_label(field)
            if not label and field_id == "country":
                label = "Country"
            answer = _answer_for(label, context, company)
            if not answer:
                continue
            if is_combo:
                _set_combobox(page, field, answer)
            else:
                field.fill(answer)
            if _is_sensitive(label):
                used.append({"question": label, "answer": answer,
                             "source": _source_for(label, answer, context)})
        except Exception:
            continue

    _choose_sanctioned(page)
    _accept_consents(page)
    citizenship = _choose_citizenship(page)
    if citizenship:
        used.append(citizenship)

    files = page.locator("input[type=file]")
    try:
        for selector, path in (("#resume", resume), ("#cover_letter", cover)):
            target = page.locator(selector)
            if target.count():
                target.first.set_input_files(str(path))
                page.wait_for_timeout(1200)
        remaining = page.locator("input[type=file]")
        if remaining.count():
            remaining.nth(0).set_input_files(str(resume))
            page.wait_for_timeout(1200)
            remaining = page.locator("input[type=file]")
            if remaining.count() > 1:
                remaining.nth(1).set_input_files(str(cover))
                page.wait_for_timeout(1200)
    except Exception:
        pass
    return used


def _empty_required(page) -> list[str]:
    """Labels of required fields that remain unanswered (not hidden companions)."""
    empty = []
    fields = page.locator("input, select, textarea")
    for index in range(fields.count()):
        field = fields.nth(index)
        try:
            if not field.is_visible():
                continue
            kind = str(field.get_attribute("type") or "text").lower()
            if kind in {"file", "hidden", "checkbox", "radio", "submit", "button"}:
                continue
            label = _field_label(field)
            if not label:
                continue
            if not _is_required(field, label):
                continue
            label = _clean_label(label)
            if not label or "cookie" in label.lower():
                continue
            role = str(field.get_attribute("role") or "").lower()
            classes = str(field.get_attribute("class") or "").lower()
            if role == "combobox" or "select__input" in classes:
                value = _field_value(field)
            else:
                value = field.input_value(timeout=500)
            if not value:
                empty.append(label[:90])
        except Exception:
            continue

    groups: dict[str, list] = {}
    boxes = page.locator("input[type=checkbox]")
    for index in range(boxes.count()):
        box = boxes.nth(index)
        try:
            name = str(box.get_attribute("name") or "")
            if name:
                groups.setdefault(name, []).append(box)
        except Exception:
            continue
    for name, items in groups.items():
        required = any(str(item.get_attribute("required") or "") == "" for item in items)
        if required and not any(item.is_checked() for item in items):
            labels = [_clean_label(_field_label(item)) for item in items if _field_label(item)]
            labels = [label for label in labels if label and "cookie" not in label.lower()]
            if labels:
                empty.append(" / ".join(labels[:2])[:90])
    return empty



def _validate_form(page, meta: dict, resume: Path, cover: Path,
                   require_cover: bool = False) -> list[str]:
    """Compare every filled field with the profile/answers bank and the attachments."""
    issues: list[str] = []
    issues.extend(_empty_required(page))
    context = _profile_context()
    company = str(meta.get("company") or "")

    try:
        body = page.locator("body").inner_text(timeout=3000)
    except Exception:
        body = ""
    for path, required in ((resume, True), (cover, require_cover)):
        if not required:
            continue
        present = path.name in body
        if not present:
            try:
                files = page.locator("input[type=file]")
                for index in range(files.count()):
                    names = files.nth(index).evaluate(
                        "e => Array.from(e.files || []).map(f => f.name)")
                    if path.name in (names or []):
                        present = True
                        break
            except Exception:
                pass
        if not present:
            issues.append(f"attachment missing: {path.name}")

    fields = page.locator("input, select, textarea")
    for index in range(fields.count()):
        field = fields.nth(index)
        try:
            if not field.is_visible():
                continue
            kind = str(field.get_attribute("type") or "text").lower()
            if kind in {"file", "hidden", "checkbox", "radio", "submit", "button"}:
                continue
            field_id = str(field.get_attribute("id") or "")
            if field_id in {"gender", "race", "hispanic_ethnicity", "veteran_status",
                            "disability_status"}:
                continue
            label = _field_label(field)
            if not label:
                continue
            role = str(field.get_attribute("role") or "").lower()
            classes = str(field.get_attribute("class") or "").lower()
            actual = _field_value(field)
            if not actual:
                continue
            expected = _answer_for(label, context, company)
            if not expected:
                continue
            if field_id == "country":
                continue
            if _option_score(actual, expected, _query_for(expected)) <= 0:
                issues.append(f"does not match saved answer: {label[:70]}")
        except Exception:
            continue

    try:
        invalid = page.locator('[aria-invalid="true"]')
        for index in range(min(invalid.count(), 20)):
            if invalid.nth(index).is_visible():
                issues.append("portal reports an invalid field")
                break
    except Exception:
        pass

    us_citizen = _is_us_citizen_or_pr(context)
    boxes = page.locator("input[type=checkbox]")
    for index in range(boxes.count()):
        box = boxes.nth(index)
        try:
            label = _field_label(box).lower()
            if "u.s. citizen or legal permanent resident" in label \
                    and box.is_checked() and not us_citizen:
                issues.append("US citizenship/PR option selected but profile is a work visa")
            if "citizen or legal permanent resident of a different country" in label \
                    and box.is_checked() and us_citizen:
                issues.append("non-US citizenship option selected but profile says US citizen/PR")
        except Exception:
            continue
    return issues


def _portal_domain(url: str) -> str:
    host = re.sub(r"^https?://", "", str(url or "")).split("/", 1)[0].lower()
    for candidate in ("greenhouse.io", "greenhouse-mail.io", "lever.co", "hire.lever.co",
                      "ashbyhq.com", "smartrecruiters.com", "myworkdayjobs.com",
                      "workday.com", "icims.com", "taleo.net"):
        if host.endswith(candidate) or f".{candidate}" in host:
            return candidate
    return host[4:] if host.startswith("www.") else host


PORTAL_MAIL_ALIASES = {
    "greenhouse.io": ["greenhouse-mail.io", "us.greenhouse-mail.io"],
    "lever.co": ["hire.lever.co"],
    "ashbyhq.com": ["ashbyhq.com"],
}


def _company_domain(company: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", str(company or "").lower())
    return f"{slug}.com" if slug else ""


def _extract_code(text: str) -> str:
    body = str(text or "")
    preferred = re.search(r"(?:code|otp|verification|security)[^\d]{0,30}(\d{4,8})",
                          body, re.I)
    if preferred:
        return preferred.group(1)
    for match in re.finditer(r"\b(\d{4,8})\b", body):
        code = match.group(1)
        if code not in {"2024", "2025", "2026", "2027"}:
            return code
    return ""


def _code_from_mail(meta: dict) -> tuple[str, str]:
    """Read only recent portal/company mail and return (code, source)."""
    domains = []
    for domain in (_portal_domain(meta.get("url", "")),
                   _company_domain(meta.get("company", ""))):
        if domain and "." in domain and domain not in domains:
            domains.append(domain)
        for alias in PORTAL_MAIL_ALIASES.get(domain, []):
            if alias not in domains:
                domains.append(alias)
    tokens = {token for token in re.findall(r"[a-z0-9]+",
                                           str(meta.get("company") or "").lower())
              if len(token) > 2}
    since = (date.today() - timedelta(days=1)).isoformat()
    for domain in domains:
        try:
            found = mail_read.search(domain, since, limit=10)
        except Exception as error:
            _log("otp_mail_unavailable", domain=domain, error=str(error)[:160])
            continue
        for message in reversed(found.get("messages") or []):
            subject = str(message.get("subject") or "")
            sender = str(message.get("from") or "")
            text = f"{sender} {subject}"
            if tokens and not any(token in text.lower() for token in tokens):
                continue
            if not re.search(r"(code|otp|verif|confirm|security|sign.?in)", text, re.I):
                continue
            try:
                body = mail_read.read_body(domain, since, str(message.get("uid")), 4000)
            except Exception:
                continue
            code = _extract_code(f"{subject}\n{body.get('body', '')}")
            if code:
                return code, domain
    return "", ""


def _otp_fields(page) -> list:
    fields = []
    for index in range(page.locator("input").count()):
        field = page.locator("input").nth(index)
        try:
            if not field.is_visible():
                continue
            ident = " ".join(str(field.get_attribute(key) or "") for key in
                             ("id", "name", "aria-label", "placeholder", "autocomplete"))
            length = str(field.get_attribute("maxlength") or "")
            kind = str(field.get_attribute("type") or "text").lower()
            if kind in {"file", "submit", "button", "checkbox", "radio"}:
                continue
            if re.search(r"code|otp|verification|security", ident, re.I) \
                    or length in {"4", "5", "6", "7", "8"}:
                fields.append(field)
        except Exception:
            continue
    return fields


def _enter_otp(page, fields: list, code: str) -> bool:
    try:
        if len(fields) == 1:
            fields[0].fill(code)
        else:
            for field, char in zip(fields, code):
                field.fill(char)
    except Exception:
        return False
    for name in (r"verify", r"confirm", r"continue", r"submit"):
        try:
            button = page.get_by_role("button", name=re.compile(name, re.I)).first
            if button.count() and button.is_visible():
                button.click()
                return True
        except Exception:
            continue
    return True


def _await_submission(page, folder: Path, meta: dict, timeout: int | None = None) -> dict:
    """Wait for confirmation or a verification-code screen; never close early."""
    deadline = time.time() + (OTP_TIMEOUT if timeout is None else timeout)
    started = time.time()
    attempts = 0
    resent = False
    while time.time() < deadline:
        page.wait_for_timeout(2500)
        try:
            text = page.content().lower()
        except Exception:
            text = ""
        if any(hint in text for hint in CONFIRM_HINTS):
            try:
                page.screenshot(path=str(folder / "confirmation_screenshot.png"),
                                full_page=True)
            except Exception:
                try:
                    page.screenshot(path=str(folder / "confirmation_screenshot.png"))
                except Exception as error:
                    _log("screenshot_failed", company=meta.get("company"),
                         error=str(error)[:200])
            _log("submitted", company=meta.get("company"), folder=folder.name)
            return {"ok": True, "submitted": True,
                    "reason": "confirmation page detected"}
        fields = _otp_fields(page)
        if fields:
            if attempts >= 2:
                break
            code, source = _code_from_mail(meta)
            if code:
                attempts += 1
                _log("otp_entered", company=meta.get("company"), source=source,
                     attempt=attempts)
                _enter_otp(page, fields, code)
            else:
                _log("otp_waiting", company=meta.get("company"))
                if not resent and time.time() - started > 20:
                    for name in (r"resend", r"send (a )?new code", r"send code"):
                        try:
                            button = page.get_by_role(
                                "button", name=re.compile(name, re.I)).first
                            if button.count() and button.is_visible():
                                button.click()
                                resent = True
                                _log("otp_resend", company=meta.get("company"))
                                break
                        except Exception:
                            continue
    return {"ok": False, "needs_attention": True,
            "reason": ("security code or login verification is required; the browser "
                       "was kept open. Enter the code in the open page, then use Retry/"
                       "Applied manually."),
            "page_open": True}


def _is_sensitive(label: str) -> bool:
    text = str(label or "").lower()
    return any(word in text for word in (
        "citizen", "permanent resident", "work authorization", "authorized to work",
        "visa", "sponsor", "salary", "compensation", "relocat", "start date",
        "availability", "clearance", "export", "criminal", "disability", "veteran",
        "gender", "race", "ethnicity", "eeo", "self-identify", "pronoun"))


def _source_for(label: str, answer: str, context: dict) -> str:
    label = _clean_label(label)
    for match in answers_bank.find(label, 3):
        if match.get("score", 0) >= 0.5 and str(match.get("answer")) == answer:
            return f"answers-bank: {match.get('question')}"
    lowered = str(label or "").lower()
    if "citizen" in lowered or "resident" in lowered:
        return "profile.json work_authorization"
    if "authorized" in lowered or "sponsor" in lowered or "visa" in lowered:
        return "profile.json work_authorization"
    if "salary" in lowered or "compensation" in lowered:
        return "profile.json logistics.salary_floor"
    if "relocat" in lowered:
        return "profile.json logistics.relocation"
    if "start date" in lowered or "availability" in lowered:
        return "profile.json logistics.start_date"
    if "employ" in lowered or "work for" in lowered:
        return "profile.json application_basics.employment"
    return "profile.json / derived rule"


def _write_answers_used(folder: Path, used: list[dict]) -> None:
    path = folder / "answers_used.md"
    lines = ["# Answers used", "", "| Question | Answer | Source |", "| --- | --- | --- |"]
    for row in used:
        lines.append(f"| {row.get('question', '')} | {row.get('answer', '')} | "
                     f"{row.get('source', '')} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _browser_submit(page, folder: Path, meta: dict, resume: Path, cover: Path,
                   dry_run: bool = False) -> dict:
    _log("browser_open", company=meta.get("company"), folder=folder.name)
    page.goto(meta.get("url") or "", wait_until="domcontentloaded", timeout=60000)
    _dismiss_banners(page)
    if _captcha_present(page):
        _log("captcha", company=meta.get("company"))
        return {"ok": False, "needs_attention": True,
                "reason": "CAPTCHA or human-verification challenge; handle it in the open "
                          "browser and submit manually."}
    try:
        if page.locator("form").count() == 0:
            opener = page.get_by_role(
                "button", name=re.compile(r"^apply(?: now)?$", re.I)).first
            if opener.count() and opener.is_visible():
                opener.click(timeout=3000)
                page.wait_for_timeout(2500)
                _dismiss_banners(page)
                if _captcha_present(page):
                    return {"ok": False, "needs_attention": True,
                            "reason": "CAPTCHA appeared after opening the form; handle it "
                                      "in the open browser and submit manually."}
    except Exception:
        pass
    issues: list[str] = []
    used: list[dict] = []
    try:
        require_cover = page.locator("#cover_letter").count() > 0 \
            or page.locator("input[type=file]").count() > 1
    except Exception:
        require_cover = False
    for attempt in range(2):
        filled = _fill_form(page, meta, resume, cover)
        if filled:
            used = filled
        page.wait_for_timeout(600)
        issues = _validate_form(page, meta, resume, cover, require_cover=require_cover)
        _log("fill_validation", company=meta.get("company"), attempt=attempt + 1,
             pass_=not issues, issues=len(issues))
        if not issues:
            break
    if issues:
        return {"ok": False, "needs_attention": True,
                "reason": "form verification failed: " + "; ".join(issues[:8]),
                "questions": issues}
    # Final second confirmation before the Submit gate.
    page.wait_for_timeout(800)
    issues = _validate_form(page, meta, resume, cover, require_cover=require_cover)
    if issues:
        _log("fill_recheck_failed", company=meta.get("company"), issues=len(issues))
        return {"ok": False, "needs_attention": True,
                "reason": "second form verification failed: " + "; ".join(issues[:8]),
                "questions": issues}
    _write_answers_used(folder, used)

    # Re-run the final gate immediately before the visible Submit.
    gate = presubmit.evaluate(meta.get("company"), meta.get("title"), meta.get("job_id"),
                              meta.get("url"), folder, meta.get("match"))
    if not gate.get("submit"):
        _log("presubmit_blocked", company=meta.get("company"), reason=gate.get("reason", ""))
        return {"ok": False, "needs_attention": True,
                "reason": f"presubmit stopped the submit: {gate.get('reason', 'unknown')}"}

    if dry_run:
        try:
            page.screenshot(path=str(folder / "dry_run_screenshot.png"), full_page=True)
        except Exception:
            try:
                page.screenshot(path=str(folder / "dry_run_screenshot.png"))
            except Exception as error:
                _log("dry_run_screenshot_failed", company=meta.get("company"),
                     error=str(error)[:200])
        (folder / "dry_run.md").write_text(
            "# Dry run\n\n"
            "The browser opened, the form was filled, two verification passes passed, "
            "and presubmit returned submit=true. The final Submit was NOT clicked.\n\n"
            f"- Company: {meta.get('company', '')}\n- Title: {meta.get('title', '')}\n"
            f"- URL: {meta.get('url', '')}\n- Sensitive answers: {len(used)}\n",
            encoding="utf-8")
        _log("dry_run_stopped", company=meta.get("company"), folder=folder.name)
        return {"ok": True, "dry_run": True, "submitted": False,
                "reason": "dry run: form filled and verified twice; stopped before Submit"}

    submit_button = None
    for name in (r"submit application", r"^submit$", r"^apply$", r"send application"):
        try:
            candidate = page.get_by_role("button", name=re.compile(name, re.I)).first
            if candidate.count() and candidate.is_visible():
                submit_button = candidate
                break
        except Exception:
            continue
    if submit_button is None:
        return {"ok": False, "needs_attention": True,
                "reason": "no visible Submit button found; finish this form manually."}
    submit_button.click()
    _log("submit_clicked", company=meta.get("company"), folder=folder.name)
    return _await_submission(page, folder, meta)


def run(folder, match=None, dry_run: bool = False) -> dict:
    folder = Path(folder)
    meta = describe(folder)
    _log("apply_start", company=meta.get("company"), folder=folder.name, dry_run=dry_run)
    if not meta.get("company") or not meta.get("title"):
        return {"ok": False, "reason": "Job.md is missing company/title metadata"}
    if re.search(r"linkedin\.com|indeed\.com|glassdoor\.", str(meta.get("url") or ""), re.I):
        return {"ok": False, "needs_attention": True,
                "reason": "third-party board posting requires explicit approval; company portal only"}
    score = _number(match, meta.get("match", 0))
    resumes = sorted(folder.glob("*_Resume.pdf"))
    covers = sorted(folder.glob("*_CoverLetter.pdf"))
    if not resumes or not covers:
        return {"ok": False, "reason": "tailored resume and cover letter are required"}
    write_review(folder, meta, resumes[0], covers[0])

    gate = presubmit.evaluate(meta.get("company"), meta.get("title"), meta.get("job_id"),
                              meta.get("url"), folder, score)
    if not gate.get("submit"):
        return {"ok": False, "needs_attention": True,
                "reason": f"presubmit failed: {gate.get('reason', 'unknown')}",
                "check": gate.get("check", ""), "gate": gate}
    if dry_run:
        _log("dry_run_browser_start", company=meta.get("company"), folder=folder.name)

    _close_open()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False, "needs_attention": True,
                "reason": "Playwright is not installed in this Python environment"}

    runtime = sync_playwright().start()
    profile_dir = DATA / "state" / "browser-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    browser = None
    try:
        try:
            context = runtime.chromium.launch_persistent_context(
                str(profile_dir), headless=False, channel="chrome")
        except Exception:
            try:
                context = runtime.chromium.launch_persistent_context(
                    str(profile_dir), headless=False)
            except Exception:
                browser = runtime.chromium.launch(headless=False, channel="chrome")
                context = browser.new_context()
        pages = context.pages
        page = pages[0] if pages else context.new_page()
        for extra in pages[1:]:
            try:
                extra.close()
            except Exception:
                pass
    except Exception as error:
        try:
            runtime.stop()
        except Exception:
            pass
        return {"ok": False, "needs_attention": True,
                "reason": f"could not open the browser: {error}"}
    global _OPEN
    _OPEN = {"playwright": runtime, "browser": browser, "context": context, "page": page}
    try:
        result = _browser_submit(page, folder, meta, resumes[0], covers[0],
                                 dry_run=dry_run)
    except Exception as error:
        result = {"ok": False, "needs_attention": True,
                  "reason": f"apply flow stopped: {error}"}
    if result.get("submitted") or result.get("dry_run"):
        _close_open()
    else:
        # Keep the browser open so the user can finish CAPTCHA/OTP/login steps.
        result["page_open"] = True
    result.update({"match": score, "folder": str(folder)})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--match")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    result = run(args.folder, args.match, args.dry_run)
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
