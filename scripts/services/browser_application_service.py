"""Visible-browser employer application runner (fast-track auto-submission).

Opens one employer application page with Playwright, dismisses cookie
banners, extracts form fields, fills them from approved/intended answers,
reads the entered values back, verifies them (plus required fields, pauses,
and employer identity), runs the existing workflow submission blockers, and
— only when standing submission authorization is enabled and every check
passes — clicks the real Submit control and waits for employer confirmation.
An application is recorded as submitted only after confirmation is seen;
uncertain outcomes are reported without recording or retrying.

The page object is duck-typed (open/text/fields/fill/click_submit/close), so
unit tests drive it with a fake page; production uses the Playwright adapter.
No answer is invented here: intended answers come from the caller or from
workflow-approved records only.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from . import preferences_service, workflow_service as wf

_VISIBLE_PREDICATE = """
const visible = el => { const s = getComputedStyle(el); const r = el.getBoundingClientRect();
  return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0; };
"""

_LABEL_FOR_JS = """
const containerLabel = el => {
  let node = el;
  for (let d = 0; d < 5 && node; d++) {
    node = node.parentElement; if (!node) break;
    const labEl = node.querySelector(':scope > label, :scope > legend');
    if (labEl && labEl.innerText.trim()) return labEl.innerText.trim();
    const t = (node.innerText || '').trim();
    if (t.length > 10 && t.length < 300) {
      const own = (el.innerText || '').trim();
      const cleaned = (own ? t.split(own).join('') : t).trim().replace(/\\s+/g, ' ');
      if (cleaned) return cleaned;
    }
  }
  return '';
};
const labelFor = el => {
  if (el.labels && el.labels.length) return el.labels[0].innerText.trim();
  const wrap = el.closest('label'); if (wrap) { const t = wrap.innerText.trim(); if (t) return t; }
  // AccName precedence: aria-labelledby beats aria-label. Workday puts the
  // real question in labelledby and only state ("Select One Required") in
  // aria-label; reversing the order hid every questionnaire question.
  const lb = el.getAttribute('aria-labelledby');
  if (lb) { const t = lb.split(/\\s+/).map(id => document.getElementById(id)?.innerText || '').join(' ').trim(); if (t) return t; }
  const al = el.getAttribute('aria-label');
  // State-only aria-labels ("Select One Required") carry no field identity;
  // fall through to the container question text below.
  if (al && !/^\\s*(select one|required)\\b/i.test(al.trim())) return al.trim();
  const isDropControl = el.getAttribute('aria-haspopup') === 'listbox' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA';
  if (isDropControl) { const ct = containerLabel(el); if (ct) return ct; }
  if (al) return al.trim();
  return (el.getAttribute('placeholder') || el.getAttribute('data-automation-id') || el.name || el.id || '').trim();
};
const fieldsetLabel = el => { const fs = el.closest('fieldset'); const leg = fs ? fs.querySelector(':scope > legend') : null; return leg ? leg.innerText.trim() : ''; };
const selectedChipValue = el => {
  // Token/multiselect inputs (e.g. Workday country phone code) keep an
  // always-empty text value; the committed selection renders as a chip
  // ("1 item selected, United States of America (+1)") in the container.
  let node = el;
  for (let d = 0; d < 4 && node; d++) {
    node = node.parentElement; if (!node) break;
    const t = (node.innerText || '').trim().replace(/\\s+/g, ' ');
    const m = t.match(/\\d+ items? selected,\\s*(.+)$/);
    if (m) return m[1].trim();
  }
  return '';
};
const displayValueOf = el => { const v = (el.value || '').trim(); return v || selectedChipValue(el); };
const keyOfEl = el => [el.name || '', el.id || '', labelFor(el) || fieldsetLabel(el)];
const findByKey = (els, key) => {
  const exact = els.filter(el => { const k = keyOfEl(el); return k[0] === key[0] && k[1] === key[1] && k[2] === key[2]; });
  if (exact.length) return exact[0];
  if (key[1]) { const byId = els.filter(el => (el.id || '') === key[1]); if (byId.length) return byId[0]; }
  if (key[2]) { const byLabel = els.filter(el => keyOfEl(el)[2] === key[2]); if (byLabel.length) return byLabel[0]; }
  // Fuzzy fallback: some dropdowns (Workday aria-haspopup=listbox buttons)
  // embed the CURRENT value in their aria-label ("Field Select One" ->
  // "Field <chosen>"), so the label changes after selection. Match by the
  // longest unique common prefix instead of exact equality.
  if (key[2]) {
    const cleanS = s => (s || '').toLowerCase().replace(/[\\u200b-\\u200d\\ufeff]/g, '').replace(/\\s+/g, ' ').trim();
    const kl = cleanS(key[2]);
    let best = null, bestScore = 0, tie = false;
    for (const el of els) {
      const cand = cleanS(keyOfEl(el)[2]);
      let i = 0; while (i < kl.length && i < cand.length && kl[i] === cand[i]) i++;
      if (i > bestScore) { bestScore = i; best = el; tie = false; }
      else if (i === bestScore && i > 0) { tie = true; }
    }
    if (best && !tie && bestScore >= 12) return best;
  }
  return null;
};
"""

_EXTRACT_JS = "() => {\n" + _VISIBLE_PREDICATE + _LABEL_FOR_JS + """
const els = [...document.querySelectorAll('input, select, textarea, [role="combobox"], button[data-automation-id="wd-dropdown"], button[aria-haspopup="listbox"]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
return { title: document.title || '', fields: els.map((el, index) => {
  const isCombo = ((el.getAttribute('role') === 'combobox' || (el.getAttribute('data-automation-id') || '') === 'wd-dropdown' || el.getAttribute('aria-haspopup') === 'listbox') && el.tagName !== 'SELECT' && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA');
  const type = isCombo ? 'combobox' : (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
  const lab = labelFor(el) || fieldsetLabel(el);
  const f = {index, tag: el.tagName.toLowerCase(), type, name: el.name || '', id: el.id || '',
    label: lab, required: !!(el.required || el.getAttribute('aria-required') === 'true' || /\\*\\s*$/.test(lab) || /\\brequired\\b/i.test(lab)),
    value: '', checked: false, multiple: false, options: [], group_label: ''};
  if (isCombo) { f.value = (el.innerText || '').replace(/[\\u200b-\\u200d\\ufeff]/g, '').trim().replace(/\\s+/g, ' '); return f; }
  if (type === 'radio') {
    // Radio inputs carry only their option text ("Yes"/"No") as label; the
    // actual question is the fieldset legend / container label. Storing it
    // as group_label lets matching address the group by its question.
    f.group_label = fieldsetLabel(el) || containerLabel(el);
    if (/\\*/.test(f.group_label) || /\\brequired\\b/i.test(f.group_label)) f.required = true;
  }
  if (el.tagName === 'SELECT') {
    f.multiple = !!el.multiple;
    f.options = [...el.options].map(o => ({value: o.value, label: o.text.trim()}));
    f.value = el.multiple ? [...el.selectedOptions].map(o => o.value) : (el.value || '');
  } else if (type === 'checkbox' || type === 'radio') { f.checked = !!el.checked; f.value = el.value || ''; }
  else { f.value = displayValueOf(el); }
  return f;
})};
}"""

_FILL_JS = "(assignments) => {\n" + _VISIBLE_PREDICATE + """
const els = [...document.querySelectorAll('input, select, textarea, [role="combobox"], button[data-automation-id="wd-dropdown"], button[aria-haspopup="listbox"]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
const setNative = (el, v) => { const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const d = Object.getOwnPropertyDescriptor(proto, 'value'); if (d && d.set) d.set.call(el, v); else el.value = v; };
const fire = el => { el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); };
const scrollFocus = el => { try { el.scrollIntoView({block: 'center', inline: 'nearest'}); } catch (e) {} try { el.focus(); } catch (e) {} };
const truthy = v => v === true || v === 1 || ['true','yes','y','1','on'].includes(String(v ?? '').trim().toLowerCase());
const results = [];
for (const a of assignments) {
  try {
    if (a.kind === 'radio') {
      const radios = els.filter(e => e.type === 'radio' && e.name === a.name);
      const want = String(a.value).trim().toLowerCase();
      const target = radios.find(e => String(e.value).toLowerCase() === want)
        || radios.find(e => ((e.labels && e.labels[0]) ? e.labels[0].innerText : '').trim().toLowerCase() === want);
      if (!target) throw new Error('radio option not found');
      scrollFocus(target);
      if (!target.checked) target.click();
      results.push({index: a.indexes && a.indexes[0] !== undefined ? a.indexes[0] : -1, ok: !!target.checked});
    } else {
      const el = els[a.index]; if (!el) throw new Error('field missing');
      scrollFocus(el);
      if (el.tagName === 'SELECT') {
        if (el.multiple) { const want = (Array.isArray(a.value) ? a.value : [a.value]).map(x => String(x).trim().toLowerCase());
          [...el.options].forEach(o => { o.selected = want.includes(o.value.toLowerCase()) || want.includes(o.text.trim().toLowerCase()); });
        } else { const want = String(a.value).trim().toLowerCase();
          const opt = [...el.options].find(o => o.value.toLowerCase() === want || o.text.trim().toLowerCase() === want);
          if (!opt) throw new Error('option not found'); el.value = opt.value; }
        fire(el); results.push({index: a.index, ok: true});
      } else if (el.tagName === 'BUTTON' || el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox') {
        // Index-based fallback cannot commit custom dropdowns (menu must be
        // opened, then an option clicked); fail closed rather than fake-set.
        results.push({index: a.index, ok: false, error: 'combobox requires key phase'});
      } else if (el.type === 'checkbox') { const want = truthy(a.value); if (el.checked !== want) el.click(); fire(el);
        results.push({index: a.index, ok: el.checked === want});
      } else { el.focus(); setNative(el, String(a.value)); fire(el); results.push({index: a.index, ok: true}); }
    }
  } catch (e) { results.push({index: a.index !== undefined ? a.index : -1, ok: false, error: String(e)}); }
}
return results;
}"""

_FILL_BY_KEY_JS = "(assignment) => {\n" + _VISIBLE_PREDICATE + _LABEL_FOR_JS + """
const els = [...document.querySelectorAll('input, select, textarea, [role="combobox"], button[data-automation-id="wd-dropdown"], button[aria-haspopup="listbox"]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
const setNative = (el, v) => { const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const d = Object.getOwnPropertyDescriptor(proto, 'value'); if (d && d.set) d.set.call(el, v); else el.value = v; };
const fire = el => { el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); };
const scrollFocus = el => { try { el.scrollIntoView({block: 'center', inline: 'nearest'}); } catch (e) {} try { el.focus(); } catch (e) {} };
const truthy = v => v === true || v === 1 || ['true','yes','y','1','on'].includes(String(v ?? '').trim().toLowerCase());
try {
  const el = findByKey(els, assignment.key);
  if (!el) return {index: assignment.index, ok: false, error: 'field not found by key'};
  scrollFocus(el);
  if (el.tagName === 'SELECT') {
    if (el.multiple) { const want = (Array.isArray(assignment.value) ? assignment.value : [assignment.value]).map(x => String(x).trim().toLowerCase());
      [...el.options].forEach(o => { o.selected = want.includes(o.value.toLowerCase()) || want.includes(o.text.trim().toLowerCase()); });
    } else { const want = String(assignment.value).trim().toLowerCase();
      const opt = [...el.options].find(o => o.value.toLowerCase() === want || o.text.trim().toLowerCase() === want);
      if (!opt) throw new Error('option not found'); el.value = opt.value; }
    fire(el); return {index: assignment.index, ok: true};
  } else if (el.getAttribute('role') === 'combobox' || (el.getAttribute('data-automation-id') || '') === 'wd-dropdown' || el.getAttribute('aria-haspopup') === 'listbox') {
    // Custom dropdown (e.g. Workday wd-dropdown, React-select): opening the
    // menu is phase one; the Python adapter then clicks the matching option
    // and re-verifies the committed text (see _PlaywrightPage.fill).
    el.click(); return {index: assignment.index, ok: true, needsOption: true};
  } else if (el.type === 'checkbox') { const want = truthy(assignment.value); if (el.checked !== want) el.click(); fire(el);
    return {index: assignment.index, ok: el.checked === want};
  } else { el.focus(); setNative(el, String(assignment.value)); fire(el);
    return {index: assignment.index, ok: true}; }
} catch (e) { return {index: assignment.index, ok: false, error: String(e)}; }
}"""

_DISMISS_JS = """() => { let n = 0;
  const els = [...document.querySelectorAll('button, a, [role=\"button\"]')];
  for (const el of els) { const t = (el.innerText || el.value || '').trim().toLowerCase();
    if (['accept all','accept','i accept','allow all','got it','okay','ok'].includes(t)) { el.click(); n++; if (n >= 3) break; } }
  return n; }"""

_SUBMIT_JS = """() => {
  const visible = el => { const s = getComputedStyle(el); const r = el.getBoundingClientRect();
    return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0; };
  const cands = [...document.querySelectorAll('button, input[type=\"submit\"], [role=\"button\"]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
  for (const el of cands) { const t = ((el.innerText || el.value || '') + ' ' + (el.getAttribute('aria-label') || '')).trim();
    if (/save|draft|cancel|back|previous|next/i.test(t)) continue;
    if (/(^|\\s)(submit|send application|submit application|apply now)(\\s|$)/i.test(t)) { el.click(); return {clicked: true, label: t.trim()}; } }
  return {clicked: false};
}"""

_HAS_SUBMIT_JS = """() => {
  const visible = el => { const s = getComputedStyle(el); const r = el.getBoundingClientRect();
    return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0; };
  const cands = [...document.querySelectorAll('button, input[type="submit"], [role="button"]')].filter(visible);
  return cands.some(el => { const t = ((el.innerText || el.value || '') + ' ' + (el.getAttribute('aria-label') || '')).trim();
    if (/save|draft|cancel|back|previous|next/i.test(t)) return false;
    return /(^|\\s)(submit|send application|submit application|apply now)(\\s|$)/i.test(t); });
}"""

_CHALLENGE_JS = """() => !!document.querySelector(
  'iframe[src*=\"captcha\" i], iframe[title*=\"captcha\" i], .g-recaptcha, .h-captcha, [data-sitekey]')"""

_CAPTCHA_RE = re.compile(r"captcha|recaptcha|hcaptcha|turnstile", re.I)
_MFA_RE = re.compile(r"verification code|one-time|one time pass|\bOTP\b|two-factor|two factor|multi-factor|authenticator", re.I)
_PAYMENT_RE = re.compile(r"application fee|pay now|payment required|credit card|pay the fee", re.I)
_LEGAL_LABEL_RE = re.compile(r"certif|declaration|attest|agree.*terms|terms.*agree|under penalty|i hereby", re.I)
_CONFIRM_RE = re.compile(
    r"application (was |has been )?(submitted|received)|thank you for applying|"
    r"successfully applied|we received your application|application confirmation|"
    r"thanks for applying", re.I)

_SKIP_INPUT_TYPES = {"hidden", "submit", "button", "reset", "image"}


def _norm(value) -> str:
    text = str(value or "")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    return " ".join(text.casefold().split()).strip(" ?*:")


def _ack_equivalent(expected, actual) -> bool:
    """True when a Yes/No answer matches an acknowledge-style option text.

    Some portals (e.g. Workday questionnaire acknowledgments) offer
    "I acknowledge" / "I do not acknowledge" instead of Yes/No. A Yes
    answer commits the affirmative acknowledgment and vice versa.
    """
    e = _norm(expected)
    a = _norm(actual)
    if not a or "acknowledge" not in a:
        return False
    negative = ("do not" in a or "not acknowledge" in a
                or "decline" in a or "disagree" in a)
    if e in ("yes", "y", "true", "i acknowledge", "acknowledge"):
        return not negative
    if e in ("no", "n", "false", "i do not acknowledge", "do not acknowledge"):
        return negative
    return False


def _mandatory_checks_payload(completeness_failures, accuracy_failures) -> dict:
    """The two mandatory pre-Submit checks (fail-closed by construction).

    Check 1 (completeness): every required field resolved and non-empty,
    correct documents attached with uploads settled/associated, at least one
    verified assignment. Check 2 (accuracy): every entered value read back
    exactly as intended from approved profile/Answer Bank sources, employer
    and position identity match the intended posting, and the form is
    unchanged since verification (final re-read). Submit is clicked only
    when both pass.
    """
    completeness = [str(f) for f in (completeness_failures or [])]
    accuracy = [str(f) for f in (accuracy_failures or [])]
    return {
        "check1_completeness": {"pass": not completeness, "failures": completeness},
        "check2_accuracy": {"pass": not accuracy, "failures": accuracy},
        "pass": not completeness and not accuracy,
    }


def application_form_url(url) -> str:
    """Map a Lever posting URL to its application-form route.

    Lever postings live at ``jobs.lever.co/{org}/{id}`` and their form at
    ``…/{org}/{id}/apply``. Direct ``/apply`` URLs and all other hosts are
    returned unchanged (no URL is invented for other ATS platforms; the
    Playwright adapter may still follow a real Apply link present in the DOM).
    """
    raw = str(url or "").strip()
    if not raw:
        return raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    host = (parts.hostname or "").lower()
    segments = [s for s in parts.path.split("/") if s]
    if host == "jobs.lever.co" and len(segments) == 2:
        path = parts.path.rstrip("/") + "/apply"
        return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
    return raw


def _truthy(value) -> bool:
    return value is True or value == 1 or str(value or "").strip().casefold() in (
        "true", "yes", "y", "1", "on")


def _field_candidates(field: dict) -> list:
    return [field.get("label") or "", field.get("group_label") or "",
            field.get("name") or "", field.get("id") or ""]


def match_fields(fields: list, intended: dict) -> tuple:
    """Match intended answers to extracted fields.

    Returns (assignments, unresolved_required_labels). Radio groups become one
    assignment keyed by group name. Matching is normalized exact first, then
    deterministic substring containment.
    """
    usable = [
        f for f in fields
        if f.get("type") not in _SKIP_INPUT_TYPES
        and (f.get("tag") != "button" or f.get("type") == "combobox")
    ]
    intended_items = [
        (str(q), v) for q, v in (intended or {}).items() if str(q).strip()
    ]
    assignments = []
    used_questions = set()
    used_indexes = set()

    def _find(question):
        qk = _norm(question)
        if not qk:
            return None
        # Exact field match (radio inputs are addressed only as groups below:
        # their own labels are mere option texts like "Yes"/"No").
        for f in usable:
            if f["index"] in used_indexes or f.get("type") == "radio":
                continue
            if any(_norm(c) == qk for c in _field_candidates(f) if _norm(c)):
                return ("field", f)
        # Radio groups keyed by shared name / group (question) label.
        groups = {}
        for f in usable:
            if f.get("type") == "radio" and f.get("name"):
                groups.setdefault(f["name"], []).append(f)
        for name, members in groups.items():
            keys = [_norm(name)] + [_norm(c) for m in members for c in _field_candidates(m)]
            if qk in keys or any(len(k) >= 4 and (k in qk or qk in k) for k in keys if k):
                if not any(m["index"] in used_indexes for m in members):
                    return ("radio", (name, members))
        for f in usable:
            if f["index"] in used_indexes or f.get("type") == "radio":
                continue
            for c in _field_candidates(f):
                ck = _norm(c)
                if len(ck) >= 4 and (ck in qk or qk in ck):
                    return ("field", f)
        return None

    for question, value in intended_items:
        found = _find(question)
        if not found:
            continue
        used_questions.add(question)
        kind, payload = found
        if kind == "radio":
            name, members = payload
            assignments.append({
                "kind": "radio", "name": name, "value": value,
                "label": members[0].get("group_label") or members[0].get("label") or name,
                "indexes": [m["index"] for m in members],
            })
            used_indexes.update(m["index"] for m in members)
        else:
            f = payload
            assignments.append({
                "kind": "field", "index": f["index"], "value": value,
                "label": f.get("label") or question,
                # Stable identity for read-back: SPA re-renders can shift DOM
                # indexes between matching and verification.
                "key": [f.get("name") or "", f.get("id") or "", f.get("label") or ""],
            })
            used_indexes.add(f["index"])

    unresolved = []
    grouped_radio_indexes = {
        idx for a in assignments if a["kind"] == "radio" for idx in a["indexes"]
    }
    seen_radio_groups = set()
    for f in usable:
        if not f.get("required"):
            continue
        if f["index"] in used_indexes or f["index"] in grouped_radio_indexes:
            continue
        if f.get("type") == "radio":
            group = f.get("name") or f.get("group_label") or f.get("label")
            if group in seen_radio_groups:
                continue
            seen_radio_groups.add(group)
            unresolved.append(f.get("group_label") or f.get("label") or f.get("name") or str(f["index"]))
            continue
        # A dropdown/select already carrying a real (non-placeholder) value
        # is resolved even without an intended assignment (e.g. Workday's
        # pre-selected address Country = United States of America).
        if f.get("type") in ("combobox", "select") and str(f.get("value") or "").strip() not in ("", "Select One"):
            continue
        unresolved.append(f.get("label") or f.get("name") or str(f["index"]))
    return assignments, unresolved


def _resolve_field_by_key(assignment, fields_by_index, fields):
    """Find the read-back field for an assignment by stable identity first.

    SPA forms re-render while filling, shifting DOM-order indexes; matching
    by (name, id, label) keeps verification pointed at the same element.
    Falls back to the captured index when no key match exists (fake pages,
    genuinely new/removed fields).
    """
    key = assignment.get("key") if isinstance(assignment, dict) else None
    if isinstance(key, (list, tuple)) and len(key) == 3 and any(key):
        for candidate in fields or []:
            if [candidate.get("name") or "", candidate.get("id") or "",
                    candidate.get("label") or ""] == list(key):
                return candidate
        if key[1]:
            for candidate in fields or []:
                if (candidate.get("id") or "") == key[1]:
                    return candidate
        if key[2]:
            for candidate in fields or []:
                if (candidate.get("label") or "") == key[2]:
                    return candidate
        if key[2]:
            # Fuzzy fallback (mirrors the JS findByKey): Workday dropdown
            # aria-labels embed the current value, so the label changes once
            # a selection is committed. Longest unique common prefix wins.
            wanted = _norm(key[2])
            best, best_score, tie = None, 0, False
            for candidate in fields or []:
                cand = _norm(candidate.get("label") or "")
                score = 0
                while score < len(wanted) and score < len(cand) and wanted[score] == cand[score]:
                    score += 1
                if score > best_score:
                    best, best_score, tie = candidate, score, False
                elif score == best_score and score > 0:
                    tie = True
            if best is not None and not tie and best_score >= 12:
                return best
    return fields_by_index.get(assignment.get("index"), {})


def _actual_matches(assignment, fields_by_index, fields) -> tuple:
    if assignment["kind"] == "radio":
        members = [fields_by_index[i] for i in assignment["indexes"] if i in fields_by_index]
        checked = [m for m in members if m.get("checked")]
        if not checked:
            return False, None
        want = _norm(assignment["value"])
        actual = checked[0].get("value") or ""
        label_ok = _norm(checked[0].get("label")) == want
        return (label_ok or _norm(actual) == want), actual
    field = _resolve_field_by_key(assignment, fields_by_index, fields)
    value = assignment["value"]
    if field.get("type") == "checkbox":
        return bool(field.get("checked")) == _truthy(value), field.get("checked")
    if field.get("tag") == "select":
        options = field.get("options") or []
        label_by_value = {str(o.get("value")): o.get("label") or "" for o in options}
        if field.get("multiple"):
            actual_values = field.get("value") if isinstance(field.get("value"), list) else []
            wanted = {_norm(v) for v in (value if isinstance(value, list) else [value])}
            actual_keys = set()
            for actual_value in actual_values:
                actual_keys.add(_norm(actual_value))
                actual_keys.add(_norm(label_by_value.get(str(actual_value), "")))
            return wanted <= actual_keys, actual_values
        actual_value = field.get("value")
        return (
            _norm(actual_value) == _norm(value)
            or _norm(label_by_value.get(str(actual_value), "")) == _norm(value)
        ), actual_value
    return (_norm(field.get("value")) == _norm(value)
            or _ack_equivalent(value, field.get("value") or "")), field.get("value")


def verify_readback(assignments, fields) -> list:
    by_index = {f["index"]: f for f in fields}
    mismatches = []
    for assignment in assignments:
        if assignment["kind"] == "file":
            continue
        ok, actual = _actual_matches(assignment, by_index, fields)
        if not ok:
            mismatches.append({
                "label": assignment.get("label"),
                "expected": assignment.get("value"),
                "actual": actual,
            })
    return mismatches


def detect_pauses(page_text: str, fields: list, challenge: bool = False) -> list:
    reasons = []
    text = page_text or ""
    if challenge or _CAPTCHA_RE.search(text):
        reasons.append("captcha")
    if _MFA_RE.search(text):
        reasons.append("mfa_or_verification_code")
    if any(f.get("type") == "password" for f in fields):
        reasons.append("login_password_field")
    if _PAYMENT_RE.search(text):
        reasons.append("payment_or_fee")
    for f in fields:
        label = f.get("label") or ""
        if _LEGAL_LABEL_RE.search(label):
            reasons.append(f"legal_declaration:{label}")
            break
    return reasons


def _is_nonquestion_label(label) -> bool:
    """True for extracted texts that are not application questions.

    Header utility buttons, state-only dropdown labels ("Select One
    Required"), radio option texts ("Yes"/"No"), and automation-id
    fallbacks must never register question records in the workflow.
    """
    text = str(label or "").strip()
    n = _norm(text)
    if not n or n in ("yes", "no", "select one", "select one required", "required"):
        return True
    if text.endswith("SelectorButton") or text == "utilityMenuButton":
        return True
    if re.match(r"primaryQuestionnaire--", text) or re.match(r"file-upload", text):
        return True
    if re.search(r"--[0-9a-f]{12,}", text):
        return True
    return False


def intended_from_workflow(root, key, labels, skip_labels=()) -> dict:
    """Approved intended answers for live form labels via existing review path.

    Labels in ``skip_labels`` (caller-supplied answers) are not reviewed, so
    supplying answers never resets the workflow's questions-reviewed flag.
    """
    intended = {}
    skip = {str(s) for s in (skip_labels or ())}
    for label in labels:
        question = str(label or "").strip()
        if not question or question in skip or _is_nonquestion_label(question):
            continue
        # Do not register workflow question records for labels that have
        # neither an existing per-job record nor an authorized Answer Bank
        # candidate (prefilled dropdowns, optional empty fields, and search
        # controls are not application questions; registering them would
        # block submission review). Genuinely new required questions still
        # surface via match_fields unresolved -> asker/prompt flow.
        try:
            state0 = wf.load_workflow_state(root)
            entry0 = state0["opportunities"].get(key) or {}
            if not wf._question_record(entry0, question):
                from . import unified_answer_service as _unified
                authorized = _unified.retrieve_answers(
                    question, root=root, limit=5, include_unapproved=False)
                if not authorized:
                    continue
        except Exception:
            pass
        try:
            reviewed = wf.review_question(root, key, question)
        except Exception:
            continue
        # Globally approved answers (exact or verified semantic equivalent,
        # including explicitly approved sensitive answers) reuse automatically
        # with no per-application confirmation.
        if (isinstance(reviewed, dict) and reviewed.get("auto_reusable") is True
                and reviewed.get("requires_user_confirmation") is False
                and reviewed.get("proposed_answer")):
            intended[question] = reviewed["proposed_answer"]
            continue
        state = wf.load_workflow_state(root)
        entry = state["opportunities"].get(key) or {}
        record = wf._question_record(entry, question)
        if not record:
            continue
        answer = wf._question_answer_text(record)
        if not answer:
            continue
        # Content-bound approval is mandatory: the confirmed_for_job flag
        # alone never authorizes reuse. question_confirmation_valid requires
        # the flag AND a fingerprint-valid approval bound to this
        # question/answer/application/JD version.
        try:
            confirmed = wf.question_confirmation_valid(entry, record)
        except Exception:
            confirmed = False
        if confirmed:
            intended[question] = answer
    return intended


def _vault_path():
    return Path(__file__).resolve().parents[2] / "my_profile" / "secrets" / "credentials.txt"


def _load_vault_shared() -> dict:
    """Raw vault SHARED/DEFAULT key-values for internal sign-in use only.

    Passwords obtained here are typed into the portal programmatically and
    are never included in runner results or printed.
    """
    try:
        import creds as _creds  # scripts/runtime is on sys.path in CLIs/tests
        shared, _portals = _creds._load()
        return dict(shared or {})
    except Exception:
        pass
    shared = {}
    current = None
    try:
        lines = _vault_path().read_text(encoding="utf-8-sig").splitlines()
    except Exception:
        return shared
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            continue
        if "=" in line and current in (None, "SHARED", "DEFAULT"):
            k, v = line.split("=", 1)
            shared[k.strip()] = v.strip()
    return shared


def _store_vault_keys(pairs) -> bool:
    """Persist credential keys (used before creating a new portal account)."""
    try:
        import creds as _creds
        for k, v in pairs:
            _creds._set_key(k, v)
        return True
    except Exception:
        pass
    try:
        path = _vault_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n[SHARED]\n")
            for k, v in pairs:
                fh.write(f"{k} = {v}\n")
        return True
    except Exception:
        return False


def _tenant_from_url(url) -> str:
    host = (urlsplit(str(url or "")).hostname or "").lower()
    labels = [part for part in host.split(".") if part]
    if labels and labels[0] == "www" and len(labels) > 2:
        labels = labels[1:]
    first = labels[0] if labels else ""
    return re.sub(r"[^a-z0-9_]", "_", first).strip("_")


def _workday_credentials(url, profile_email="") -> dict:
    """Vault resolution order: workday_<tenant> entry, then shared entry."""
    shared = _load_vault_shared()
    tenant = _tenant_from_url(url)
    email = (shared.get(f"workday_{tenant}_email") or shared.get("username")
             or str(profile_email or ""))
    password = shared.get(f"workday_{tenant}_password") or shared.get("password") or ""
    return {
        "tenant": tenant, "email": email, "password": password,
        "has_tenant": bool(tenant and (f"workday_{tenant}_email" in shared
                                       or f"workday_{tenant}_password" in shared)),
    }


def _generate_portal_password(length: int = 24) -> str:
    import secrets as _secrets
    import string as _string
    alphabet = _string.ascii_letters + _string.digits + "!@#$%^&*()-_=+"
    while True:
        value = "".join(_secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in value) and any(c.isupper() for c in value)
                and any(c.isdigit() for c in value)):
            return value


def _profile_email() -> str:
    try:
        from . import profile_service
        profile = profile_service.load_profile(None, default={}) or {}
        return str((profile.get("identity") or {}).get("email") or "")
    except Exception:
        return ""


class _PlaywrightPage:
    """Thin Playwright adapter exposing the duck-typed page surface."""

    def __init__(self, headless: bool = False, persistent: bool = False,
                 profile_dir=None):
        self._headless = headless
        self._persistent = persistent
        self._profile_dir = profile_dir
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._field_order = None

    def _persistent_dir(self, url):
        if self._profile_dir:
            return Path(self._profile_dir)
        tenant = _tenant_from_url(url) or "default"
        try:
            import profile_paths
            base = profile_paths.profile_root(None)
        except Exception:
            base = Path(__file__).resolve().parents[2] / "my_profile"
        return base / "secrets" / "runtime" / "browser-profiles" / tenant

    def open(self, url):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._page = None
        if self._persistent:
            # Reuse a per-tenant Chromium profile (cookies/session survive
            # between runs; sign-in becomes the exception, not the norm).
            # Any launch failure (e.g. profile locked by a live process)
            # falls back to a fresh browser below.
            try:
                pdir = self._persistent_dir(url)
                pdir.mkdir(parents=True, exist_ok=True)
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(pdir), headless=self._headless)
                self._browser = self._context
                self._page = (self._context.pages[0] if self._context.pages
                              else self._context.new_page())
            except Exception:
                self._context = None
                self._browser = None
                self._page = None
        if self._page is None:
            self._browser = self._pw.chromium.launch(headless=self._headless)
            self._page = self._browser.new_page()
        self.url = url
        self._page.goto(url, wait_until="domcontentloaded", timeout=60000)
        self._navigate_to_application_form(url)
        try:
            self.url = self._page.url
        except Exception:
            pass
        return self

    def _click_apply_link(self, external_only: bool = False) -> bool:
        """Follow a real Apply link already present in the posting DOM.

        With ``external_only``, only a link whose resolved host differs from
        the current page qualifies (e.g. a company posting page linking out
        to Workday). Same-host embedded application forms are left alone.
        """
        try:
            links = self._page.locator('a[href*="/apply"]')
            count = links.count()
            current_host = (urlsplit(self._page.url).hostname or "").lower()
            for index in range(count):
                link = links.nth(index)
                if not link.is_visible(timeout=800):
                    continue
                href = link.get_attribute("href")
                if not href:
                    continue
                resolved = urljoin(self._page.url, href)
                if external_only and (urlsplit(resolved).hostname or "").lower() == current_host:
                    continue
                self._page.goto(resolved, wait_until="domcontentloaded", timeout=60000)
                return True
        except Exception:
            pass
        return False

    def _navigate_to_application_form(self, url) -> None:
        derived = application_form_url(url)
        if derived != url:
            # Lever posting page: prefer the real Apply link, else the derived route.
            if self._click_apply_link():
                return
            try:
                self._page.goto(derived, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
            return
        # Other ATS: follow a real Apply link when no form is present yet.
        # Posting pages can also carry search/navigation controls (so the
        # extracted-field count alone is not a form signal); a visible
        # external /apply link (company page -> Workday/Greenhouse/etc.) is
        # followed even then, while same-host embedded forms stay put.
        try:
            if len(self.fields() or []) <= 1:
                self._click_apply_link()
            else:
                self._click_apply_link(external_only=True)
        except Exception:
            pass

    def dismiss_banners(self):
        try:
            return int(self._page.evaluate(_DISMISS_JS) or 0)
        except Exception:
            return 0

    def _frames(self):
        frames = []
        seen = set()
        for frame in [self._page.main_frame, *self._page.frames]:
            key = id(frame)
            if key not in seen:
                seen.add(key)
                frames.append(frame)
        return frames

    def _form_context(self):
        """(frame, extracted_data) for the frame holding the most fields.

        Employer forms commonly embed in iframes (e.g. Greenhouse job_app);
        the top document may contain almost no fields.
        """
        best_frame = self._page.main_frame
        best_data = {}
        best_count = -1
        for frame in self._frames():
            try:
                data = frame.evaluate(_EXTRACT_JS) or {}
            except Exception:
                continue
            count = len(data.get("fields") or [])
            if count > best_count:
                best_frame, best_data, best_count = frame, data, count
        return best_frame, best_data

    def text(self):
        parts = []
        try:
            parts.append(self._page.title())
        except Exception:
            pass
        for frame in self._frames():
            try:
                body = frame.evaluate("() => document.body ? document.body.innerText.slice(0, 30000) : ''")
                if body:
                    parts.append(body)
            except Exception:
                continue
        return "\n".join(str(p) for p in parts if p)

    def has_security_challenge(self):
        for frame in self._frames():
            try:
                if frame.evaluate(_CHALLENGE_JS):
                    return True
            except Exception:
                continue
        return False

    def _field_key(self, field):
        return (field.get("name") or "", field.get("id") or "",
                field.get("label") or "")

    def fields(self):
        # Embedded forms load asynchronously; poll briefly for the frame
        # holding the application fields.
        frame, data = self._form_context()
        # Poll until the field count is stable: a bare ">1 field" check
        # stops on ever-present utility buttons (language/settings) while
        # the step's real fields are still rendering after navigation.
        prev_count = -1
        for _ in range(20):
            count = len(data.get("fields") or [])
            if count > 1 and count == prev_count:
                break
            prev_count = count
            self._page.wait_for_timeout(500)
            frame, data = self._form_context()
        fields = data.get("fields") or []
        if fields:
            # Remember the LATEST extraction's field identities (name, id,
            # label), refreshed on every call: SPA forms re-render while
            # filling (shifting DOM indexes), and multi-step wizards replace
            # the whole field set per step. Caching only the very first
            # extraction (e.g. the pre-sign-in page probed during open())
            # left fill() resolving keys against a stale page's fields.
            # fill/upload/read-back resolve by this stable key at action
            # time instead of trusting indexes (see fill()).
            self._field_order = [self._field_key(f) for f in fields]
        return fields

    def _existing_upload_state(self, frame, index, key, expected, path):
        """Return {filename, size} when a settled upload already exists.

        Scrolls the upload area into view first, then inspects the file
        input and displayed attachment text. An existing attachment counts
        when it is the expected file, or a same-size PDF (the draft resume
        uploaded under a previous filename for this same application).
        """
        try:
            expected_size = Path(str(path)).resolve().stat().st_size
        except Exception:
            expected_size = None
        for _attempt in range(10):
            self._page.wait_for_timeout(500)
            try:
                state = frame.evaluate("(arg) => {\n" + _VISIBLE_PREDICATE + _LABEL_FOR_JS + """
                  const els = [...document.querySelectorAll('input, select, textarea')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
                  const f = (arg.key ? findByKey(els, arg.key) : null) || els[arg.index];
                  if (!f) return {missing: true};
                  const file = f.files && f.files[0] ? f.files[0] : null;
                  let area = ''; let n = f;
                  for (let i = 0; i < 6 && n; i++) { area += (n.innerText || '') + ' '; n = n.parentElement; }
                  return {filename: file ? file.name : null, size: file ? file.size : null,
                          area: area.replace(/\\s+/g, ' ').trim().slice(0, 600),
                          busy: !!document.querySelector('[aria-busy="true"]')};
                }""", {"index": int(index), "key": list(key) if key else None}) or {}
            except Exception:
                state = {}
            area = state.get("area") or ""
            area_low = area.lower()
            if state.get("busy") or any(
                    w in area_low for w in ("analyzing", "processing", "uploading", "please wait")):
                continue
            filename = state.get("filename")
            size = state.get("size")
            if filename and size:
                if filename.casefold() == expected.casefold():
                    return {"filename": filename, "size": size}
                if expected_size is not None and int(size) == int(expected_size):
                    return {"filename": filename, "size": size}
                return None  # a different file is attached; upload expected
            if "successfully uploaded" in area_low:
                if expected.casefold() in area_low:
                    return {"filename": expected, "size": size}
                if expected_size is not None:
                    for m in re.finditer(r"([A-Za-z0-9_.\-]+\.pdf)\s+([\d.]+)\s*KB", area):
                        if abs(float(m.group(2)) * 1024 - expected_size) <= 2048:
                            return {"filename": m.group(1), "size": size}
                return None
        return None

    def _remove_other_attachments(self, frame, expected) -> int:
        """Delete non-expected PDF attachments via their Delete controls.

        Drafts rebuilt across staged runs can accumulate stale copies
        (e.g. an earlier ``resume.pdf`` next to the named tailored PDF);
        only the expected document should remain attached.
        """
        removed = 0
        for _attempt in range(6):
            try:
                btns = frame.get_by_role(
                    "button", name=re.compile(r"^Delete .+\.pdf$", re.I))
                count = btns.count()
            except Exception:
                break
            clicked = False
            for idx in range(count):
                try:
                    item = btns.nth(idx)
                    if not item.is_visible(timeout=300):
                        continue
                    label = item.get_attribute("aria-label") or item.inner_text()
                except Exception:
                    continue
                m = re.match(r"^Delete (.+\.pdf)$", str(label or "").strip(), re.I)
                if m and m.group(1).casefold() != str(expected).casefold():
                    try:
                        item.click(timeout=3000)
                        clicked = True
                        removed += 1
                        break
                    except Exception:
                        continue
            if not clicked:
                break
            self._page.wait_for_timeout(1500)
            try:
                self.dismiss_banners()
            except Exception:
                pass
        return removed

    def _wait_for_upload_settled(self, frame, index, path, key=None) -> dict:
        """Attach one file and wait until ATS processing settles (bounded).

        Settled = expected filename attached, size > 0, and no busy/processing
        indicator (e.g. Lever “Analyzing resume…”, aria-busy) in the file area.
        A filename that is present but wrong/empty once not busy is terminal.
        """
        expected = Path(str(path)).name
        result = {"index": index, "kind": "file", "ok": False, "settled": False,
                  "filename": None, "size": None, "expected_filename": expected}
        try:
            handles = [
                h for h in frame.query_selector_all("input, select, textarea")
                if h.is_visible() or (h.get_attribute("type") or "").lower() == "file"
            ]
            target_handle = None
            if key:
                # JS-visible and Playwright-visible lists can differ in count;
                # resolve the file handle by stable key, not by JS index.
                for handle in handles:
                    try:
                        handle_key = handle.evaluate(
                            "el => [el.name || '', el.id || '', "
                            "((el.labels && el.labels[0]) ? el.labels[0].innerText.trim() "
                            ": (el.getAttribute('aria-label') || el.getAttribute('placeholder') "
                            "|| el.getAttribute('data-automation-id') || el.name || el.id || '').trim())]")
                    except Exception:
                        continue
                    if list(handle_key or []) == list(key):
                        target_handle = handle
                        break
            if target_handle is None:
                target_handle = handles[int(index)]
            # Presence first: scroll the upload area into view and check for
            # an already-attached, settled document before uploading again
            # (drafts persist server-side between staged runs).
            try:
                target_handle.evaluate(
                    "el => { try { el.scrollIntoView({block: 'center', inline: 'nearest'}); } catch (e) {} }")
            except Exception:
                pass
            existing = self._existing_upload_state(
                frame, int(index), key, expected, path)
            if existing is not None:
                result.update(existing)
                result.update({"ok": True, "settled": True, "existing": True})
                try:
                    result["removed_other_attachments"] = self._remove_other_attachments(frame, expected)
                except Exception:
                    result["removed_other_attachments"] = 0
                return result
            target_handle.set_input_files(str(Path(path).resolve()))
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"[:200]
            return result
        deadline = time.time() + 30
        attempt = 0
        while time.time() < deadline:
            attempt += 1
            if attempt in (11, 21):
                # Early sets can be ignored before the upload component's
                # change handler is ready (SPA step just rendered); re-set.
                try:
                    target_handle.set_input_files(str(Path(path).resolve()))
                except Exception:
                    pass
            try:
                state = frame.evaluate("(arg) => {\n" + _VISIBLE_PREDICATE + _LABEL_FOR_JS + """
                  const els = [...document.querySelectorAll('input, select, textarea')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
                  const f = (arg.key ? findByKey(els, arg.key) : null) || els[arg.index];
                  if (!f) return {missing: true};
                  const file = f.files && f.files[0] ? f.files[0] : null;
                  let area = ''; let n = f;
                  for (let i = 0; i < 5 && n; i++) { area += (n.innerText || '') + ' '; n = n.parentElement; }
                  return {filename: file ? file.name : null, size: file ? file.size : null,
                          area: area.replace(/\\s+/g, ' ').trim().slice(0, 600),
                          busy: !!document.querySelector('[aria-busy="true"]')};
                }""", {"index": int(index), "key": list(key) if key else None}) or {}
            except Exception:
                state = {}
            filename = state.get("filename")
            area = (state.get("area") or "").lower()
            busy = bool(state.get("busy")) or any(
                w in area for w in ("analyzing", "processing", "uploading", "please wait"))
            # Some portals (Workday) clear input.files after processing and
            # display the attached filename as text; that visible filename
            # in the upload area is settlement evidence too.
            from_area = False
            if not filename and expected.casefold() in area:
                filename = expected
                from_area = True
            result.update({"filename": filename, "size": state.get("size")})
            if filename and not busy:
                if from_area:
                    result.update({"settled": True, "ok": True})
                    try:
                        result["removed_other_attachments"] = self._remove_other_attachments(frame, expected)
                    except Exception:
                        result["removed_other_attachments"] = 0
                    return result
                settled = (filename.casefold() == expected.casefold()
                           and int(state.get("size") or 0) > 0)
                result.update({"settled": settled, "ok": settled})
                if settled:
                    try:
                        result["removed_other_attachments"] = self._remove_other_attachments(frame, expected)
                    except Exception:
                        result["removed_other_attachments"] = 0
                return result
            self._page.wait_for_timeout(500)
        return result

    def _sequential_text_fill(self, frame, assignment, key):
        """Fill one plain text field the way a human would, field by field.

        Scrolls the field into view, clicks/focuses it, selects existing
        text, types the intended value with real keystrokes, and reads the
        value back immediately. React-controlled/autocomplete inputs that
        clear on JS value-setting usually commit under real typing; when
        typing leaves a filtered listbox open, the matching option is
        clicked and the value re-read. Returns a result dict when typing
        was attempted, or None for non-text-like fields (selects,
        comboboxes, checkboxes, readonly) so the caller falls back to the
        JS key fill.
        """
        if not key:
            return None
        target = None
        try:
            handles = frame.query_selector_all(
                'input, select, textarea, [role="combobox"], '
                'button[data-automation-id="wd-dropdown"], '
                'button[aria-haspopup="listbox"]')
        except Exception:
            return None
        for handle in handles:
            try:
                hk = handle.evaluate(
                    "(el) => {\n" + _LABEL_FOR_JS + "\n return keyOfEl(el); }")
            except Exception:
                continue
            if list(hk or []) == list(key):
                target = handle
                break
        if target is None:
            return None
        try:
            desc = target.evaluate(
                "el => ({tag: el.tagName.toLowerCase(), "
                "type: (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase(), "
                "role: el.getAttribute('role') || '', "
                "haspopup: el.getAttribute('aria-haspopup') || '', "
                "readonly: !!el.readOnly})")
        except Exception:
            return None
        if desc.get("tag") not in ("input", "textarea"):
            return None
        if desc.get("type") in ("checkbox", "radio", "file", "password",
                                "hidden", "submit", "button", "reset", "image"):
            return None
        if desc.get("role") == "combobox" or desc.get("haspopup") == "listbox" \
                or desc.get("readonly"):
            return None
        value = str(assignment.get("value") if assignment.get("value") is not None else "")
        typed = False
        try:
            try:
                target.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                try:
                    target.evaluate(
                        "el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                except Exception:
                    pass
            try:
                target.click(timeout=3000)
            except Exception:
                try:
                    target.evaluate("el => el.focus()")
                except Exception:
                    pass
            try:
                self._page.keyboard.press("Control+a")
            except Exception:
                pass
            delay = 5 if len(value) <= 500 else 0
            self._page.keyboard.type(value, delay=delay)
            typed = True
            self._page.wait_for_timeout(350)
            actual = str(target.evaluate(
                "(el) => {\n" + _LABEL_FOR_JS + "\n return displayValueOf(el); }") or "")
            if _norm(actual) == _norm(value):
                return {"index": assignment.get("index"), "ok": True}
            # Autocomplete: typing may have filtered a listbox instead of
            # committing; pick the matching option, then re-read.
            clicked = False
            for _attempt in range(12):
                self._page.wait_for_timeout(250)
                try:
                    clicked = bool(frame.evaluate(
                        "(want) => {\n" + _VISIBLE_PREDICATE + """
                        const opts = [...document.querySelectorAll('[role="option"], [role="listbox"] *, [data-automation-id*="dropdownoption" i]')].filter(visible);
                        const cleanText = s => (s || '').replace(/[\\u200b-\\u200d\\ufeff]/g, '').trim().replace(/\\s+/g, ' ').toLowerCase();
                        const w = cleanText(String(want));
                        const hit = opts.find(e => cleanText(e.innerText) === w)
                          || opts.find(e => cleanText(e.innerText).includes(w))
                          || opts.find(e => w && cleanText(e.innerText) && w.includes(cleanText(e.innerText)));
                        if (hit) { hit.click(); return true; }
                        return false;
                        }""", value))
                except Exception:
                    clicked = False
                if clicked:
                    break
            if clicked:
                self._page.wait_for_timeout(600)
                try:
                    actual = str(target.evaluate(
                "(el) => {\n" + _LABEL_FOR_JS + "\n return displayValueOf(el); }") or "")
                except Exception:
                    actual = ""
                if _norm(actual) == _norm(value):
                    try:
                        target.evaluate("el => el.blur()")
                    except Exception:
                        pass
                    try:
                        self._page.keyboard.press("Escape")
                    except Exception:
                        pass
                    return {"index": assignment.get("index"), "ok": True}
            return {"index": assignment.get("index"), "ok": False,
                    "error": f"sequential-type-readback:{actual[:60]!r}"}
        except Exception as error:
            if not typed:
                return None  # typing never happened; JS fallback may work
            return {"index": assignment.get("index"), "ok": False,
                    "error": f"{type(error).__name__}: {error}"[:200]}

    def fill(self, assignments, files=None):
        files = files or {}
        frame, _ = self._form_context()
        results = []
        # Fields first, uploads last: resume parsing can re-render the SPA
        # form (shifting DOM indexes) while settling, which would misdirect
        # subsequent index-based field fills.
        field_assignments = [
            a for a in assignments if a.get("kind") not in ("file", "radio")
        ]
        radio_assignments = [a for a in assignments if a.get("kind") == "radio"]
        for assignment in field_assignments:
            index = assignment.get("index")
            key = None
            if (self._field_order is not None and isinstance(index, int)
                    and 0 <= index < len(self._field_order)):
                key = list(self._field_order[index])
            result = None
            if key:
                # Human-sequential typing first for plain text fields:
                # scroll into view, focus, type, and read back field by
                # field (React-controlled inputs clear under JS set-value).
                try:
                    seq_result = self._sequential_text_fill(frame, assignment, key)
                except Exception:
                    seq_result = None
                if isinstance(seq_result, dict):
                    results.append(seq_result)
                    continue
            if key:
                # Resolve by stable (name, id, label) identity against a fresh
                # DOM query: SPA re-renders during filling shift DOM-order
                # indexes, which misdirects index-based fills/read-back.
                try:
                    result = frame.evaluate(
                        _FILL_BY_KEY_JS,
                        {"index": index, "key": key, "value": assignment.get("value")})
                except Exception:
                    result = None
            if isinstance(result, dict) and result.get("needsOption"):
                # Phase two for custom comboboxes (Workday/React-select): the
                # menu renders asynchronously after the opening click, so wait,
                # click the option matching the intended text, then verify the
                # committed value on the element itself.
                # Poll for the rendered option: heavy SPA menus (Workday)
                # can take well over a fixed sleep to appear after the
                # opening click, especially on a cold browser/profile.
                clicked = False
                for _attempt in range(16):
                    self._page.wait_for_timeout(250)
                    try:
                        clicked = bool(frame.evaluate(
                            "(want) => {\n" + _VISIBLE_PREDICATE + """
                            const opts = [...document.querySelectorAll('[role="option"], [role="listbox"] *, [data-automation-id*="dropdownoption" i]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
                            const cleanText = s => (s || '').replace(/[\\u200b-\\u200d\\ufeff]/g, '').trim().replace(/\\s+/g, ' ').toLowerCase();
                            const w = cleanText(String(want));
                            const agreeLike = (w === 'yes' || w === 'y' || w === 'true' || w === 'i acknowledge' || w === 'acknowledge');
                            const disagreeLike = (w === 'no' || w === 'n' || w === 'false' || w === 'i do not acknowledge' || w === 'do not acknowledge');
                            const ackHit = agreeLike ? opts.find(e => { const t = cleanText(e.innerText); return t.includes('acknowledge') && !/(do not|not acknowledge|decline|disagree)/.test(t); })
                              : disagreeLike ? opts.find(e => { const t = cleanText(e.innerText); return t.includes('acknowledge') && /(do not|not acknowledge|decline|disagree)/.test(t); }) : null;
                            const hit = ackHit || opts.find(e => cleanText(e.innerText) === w)
                              || opts.find(e => cleanText(e.innerText).includes(w));
                            if (hit) { hit.click(); return true; }
                            return false;
                            }""", str(assignment.get("value"))))
                    except Exception:
                        clicked = False
                    if clicked:
                        break
                committed = False
                committed_txt = ""
                if clicked:
                    for _attempt in range(8):
                        self._page.wait_for_timeout(250)
                        try:
                            committed_txt = str(frame.evaluate(
                                "(arg) => {\n" + _VISIBLE_PREDICATE + _LABEL_FOR_JS + """
                                const els = [...document.querySelectorAll('input, select, textarea, [role="combobox"], button[data-automation-id="wd-dropdown"], button[aria-haspopup="listbox"]')].filter(el => (visible(el) || (el.tagName === 'INPUT' && el.type === 'file')) && (el.getAttribute('data-automation-id') || '') !== 'utilityMenuButton');
                                const el = findByKey(els, arg.key);
                                if (!el) return '<<no-el>>';
                                const cleanT = s => (s || '').replace(/[\\u200b-\\u200d\\ufeff]/g, '').trim().toLowerCase();
                                // Dropdown buttons carry an internal option id in
                                // their value attribute (Workday); the committed
                                // selection is the displayed text, not value.
                                const isBtnCombo = el.tagName === 'BUTTON' || el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox';
                                return cleanT(isBtnCombo ? (el.innerText || '') : (el.value || el.innerText || ''));
                                }""", {"key": key, "value": assignment.get("value")}) or "")
                        except Exception:
                            committed_txt = ""
                        committed = (_norm(assignment.get("value")) in _norm(committed_txt)
                                     or _ack_equivalent(assignment.get("value"), committed_txt))
                        if committed:
                            break
                results.append({"index": index, "ok": bool(committed),
                                **({} if committed else {
                                    "error": f"combo-not-committed clicked={clicked} button={committed_txt[:80]!r}"})})
                continue
            if isinstance(result, dict) and "ok" in result:
                results.append(result)
                continue
            try:
                fallback = frame.evaluate(_FILL_JS, [assignment]) or []
                results.extend(fallback or [{"index": index, "ok": False}])
            except Exception as error:
                results.append({"index": index, "ok": False,
                                "error": f"{type(error).__name__}: {error}"[:200]})
        if radio_assignments:
            try:
                results.extend(frame.evaluate(_FILL_JS, radio_assignments) or [])
            except Exception as error:
                for assignment in radio_assignments:
                    results.append({"index": (assignment.get("indexes") or [-1])[0],
                                    "ok": False,
                                    "error": f"{type(error).__name__}: {error}"[:200]})
        for index, path in files.items():
            file_key = None
            if (self._field_order is not None and isinstance(index, int)
                    and 0 <= index < len(self._field_order)):
                file_key = list(self._field_order[index])
            results.append(self._wait_for_upload_settled(frame, int(index), path, key=file_key))
        return results

    def click_submit(self):
        frame, _ = self._form_context()
        try:
            result = frame.evaluate(_SUBMIT_JS) or {}
            if result.get("clicked"):
                return result
        except Exception:
            pass
        try:
            return self._page.evaluate(_SUBMIT_JS) or {"clicked": False}
        except Exception:
            return {"clicked": False}

    def screenshot(self, path):
        self._page.screenshot(path=str(path))

    def has_submit_control(self) -> bool:
        frame, _ = self._form_context()
        try:
            return bool(frame.evaluate(_HAS_SUBMIT_JS))
        except Exception:
            return False

    def advance_step(self) -> bool:
        """Click the wizard continue control (Save and Continue / Next)."""
        frame, _ = self._form_context()
        for target in (frame, self._page):
            for pat in (r"Save and Continue", r"Next", r"Continue"):
                try:
                    loc = target.get_by_role("button", name=re.compile(pat, re.I))
                    if loc.count() and loc.first.is_visible(timeout=400):
                        loc.first.click(timeout=3000)
                        self._page.wait_for_timeout(1500)
                        return True
                except Exception:
                    continue
        return False

    def ensure_signed_in(self) -> bool:
        """Clear a login wall via the credential vault; create if needed.

        Workday tenants sign in with the stored workday_<tenant> credential
        (shared credential as fallback). When no tenant credential exists,
        the account is created with the resolved (or newly generated and
        vault-stored) password. Returns True only when no password form
        remains. Any failure returns False so the runner pauses safely.
        """
        pg = self._page
        if pg is None:
            return False
        try:
            def _has_password() -> bool:
                try:
                    return bool(pg.evaluate(
                        "() => !!document.querySelector('input[type=\"password\"]')"))
                except Exception:
                    return False

            if not _has_password():
                # Workday apply landing pages show no password field until
                # "Apply Manually" is clicked (never "Apply With LinkedIn").
                # The SPA may render that button seconds after navigation,
                # so poll for it instead of a single attempt.
                try:
                    self.dismiss_banners()
                except Exception:
                    pass
                for _attempt in range(20):
                    if _has_password():
                        break
                    try:
                        btn = pg.get_by_role(
                            "button", name=re.compile(r"apply manually", re.I))
                        if btn.count() and btn.first.is_visible(timeout=300):
                            btn.first.click(timeout=5000)
                            pg.wait_for_timeout(3000)
                            break
                    except Exception:
                        pass
                    pg.wait_for_timeout(500)
                if not _has_password():
                    return False
            try:
                current_url = pg.url or ""
            except Exception:
                current_url = ""
            creds = _workday_credentials(current_url or getattr(self, "url", ""),
                                         _profile_email())
            email = creds.get("email") or ""
            if not email:
                return False
            workday = "myworkdayjobs.com" in current_url
            password = creds.get("password") or ""
            if workday and creds.get("has_tenant") and password:
                try:
                    pg.get_by_role("button", name=re.compile(r"^sign in$", re.I)).first.click(timeout=5000)
                    pg.wait_for_timeout(2500)
                except Exception:
                    pass
                try:
                    pg.locator('[data-automation-id="email"]').last.fill(email, timeout=5000)
                    pg.locator('[data-automation-id="password"]').last.fill(password, timeout=5000)
                except Exception:
                    return False
                clicked = False
                try:
                    clicked = bool(pg.evaluate(
                        "() => { const el = document.querySelector('[data-automation-id=\"click_filter\"][aria-label=\"Sign In\"]') "
                        "|| document.querySelector('[data-automation-id=\"signInSubmitButton\"]'); "
                        "if (el) { el.click(); return true; } return false; }"))
                except Exception:
                    clicked = False
                if not clicked:
                    try:
                        pg.locator('[data-automation-id="signInSubmitButton"]').click(timeout=3000)
                    except Exception:
                        return False
                pg.wait_for_timeout(5000)
                return not _has_password()
            # Create-account path: persist the credential before submitting
            # so later sign-ins reuse exactly what created the account.
            if not password:
                password = _generate_portal_password()
            tenant = creds.get("tenant") or ""
            if workday and tenant:
                _store_vault_keys([(f"workday_{tenant}_email", email),
                                   (f"workday_{tenant}_password", password)])
            if workday:
                try:
                    pg.locator('[data-automation-id="email"]').first.fill(email, timeout=5000)
                    pg.locator('[data-automation-id="password"]').first.fill(password, timeout=5000)
                    verify = pg.locator('[data-automation-id="verifyPassword"]')
                    if verify.count():
                        verify.first.fill(password, timeout=5000)
                except Exception:
                    return False
                try:
                    pg.evaluate(
                        "() => { const b = document.querySelector('[data-automation-id=\"createAccountCheckbox\"]'); "
                        "if (b && !b.checked) b.click(); }")
                except Exception:
                    pass
                try:
                    pg.get_by_role("button", name=re.compile(r"create account", re.I)).first.click(timeout=5000)
                except Exception:
                    try:
                        pg.locator('[data-automation-id="createAccountSubmitButton"]').first.click(timeout=3000)
                    except Exception:
                        return False
                pg.wait_for_timeout(6000)
                self.dismiss_banners()
                return not _has_password()
            # Generic portal: labelled email/password + matching action.
            try:
                pg.get_by_label(re.compile(r"email", re.I)).first.fill(email, timeout=5000)
                pg.get_by_label(re.compile(r"password", re.I)).first.fill(password, timeout=5000)
            except Exception:
                return False
            for name in (r"^sign in$", r"^log ?in$", r"create account", r"sign up"):
                try:
                    pg.get_by_role("button", name=re.compile(name, re.I)).first.click(timeout=3000)
                    break
                except Exception:
                    continue
            else:
                return False
            pg.wait_for_timeout(5000)
            return not _has_password()
        except Exception:
            return False

    def close(self):
        for closer in (getattr(self._context, "close", None),
                       getattr(self._browser, "close", None),
                       getattr(self._pw, "stop", None)):
            try:
                if closer:
                    closer()
            except Exception:
                pass


def run_application(url, answers=None, *, key=None, root=None, submit=True,
                    headless=False, page=None, resume_path=None, cover_path=None,
                    screenshot_path=None, expected_company=None, expected_title=None,
                    confirm_timeout=15, asker=None, keep_open=False) -> dict:
    """Fill (and, when authorized, submit) one employer application.

    Statuses: blocked_authorization, blocked_workflow, blocked_no_application_form,
    paused, blocked_mismatch, filled_verified, submitted, uncertain, error.

    One continuous browser session covers login through submission: a
    login wall is cleared from the credential vault (account created and
    stored when needed), multi-step wizard forms are walked step by step
    (each step filled, read back, and verified before advancing), and
    genuinely new required questions are asked via ``asker`` (supervised
    terminal prompt) and saved to the Answer Bank for reuse. Submission
    is clicked only when authorized (standing authorization or explicit
    per-application approval for this key), workflow blockers are clean,
    and both mandatory checks pass: (1) completeness — every required
    field/document complete with uploads settled, and (2) accuracy —
    entered values match approved intended answers, employer/position
    identity matches, and a final re-read still matches. Recording and
    archiving happen only on employer confirmation. With ``keep_open``,
    a non-submitted run leaves the browser open for supervised review.
    """
    result = {
        "ok": False, "status": "error", "url": url, "workflow_key": key,
        "reasons": [], "filled": [], "mismatches": [], "unresolved": [],
        "verification": {}, "clicked_submit": False, "confirmed": False,
        "tracker": None, "asked_questions": [], "steps": 0, "browser_open": False,
        "mandatory_checks": _mandatory_checks_payload(
            ["not_evaluated"], ["not_evaluated"]),
    }
    standing = preferences_service.standing_authorization(root)
    result["standing_authorization"] = standing

    entry_job = {}
    per_application_approved = False
    if key:
        review = wf.submission_review(root, key)
        result["submission_review"] = {
            "ready_for_submission": bool(review.get("ready_for_submission")),
            "mandatory_checks": review.get("mandatory_checks"),
            "human_approved": bool(review.get("human_approved")),
        }
        if not review.get("ok") or review.get("blockers"):
            result.update(status="blocked_workflow",
                          reasons=list(review.get("blockers") or [review.get("error")]))
            return result
        entry_job = review.get("job") or {}
        expected_company = expected_company or entry_job.get("company")
        expected_title = expected_title or entry_job.get("title")
        per_application_approved = bool(
            review.get("human_approved")
            or (review.get("submission") or {}).get("approved"))
    if submit and not standing.get("enabled") and not per_application_approved:
        result.update(status="blocked_authorization",
                      reasons=["standing_authorization_disabled"])
        return result
    if key and answers:
        # Keyed (workflow) runs may only use workflow-approved intended
        # answers. Caller-supplied --answers is a URL-mode-only convenience
        # and must never bypass Answer Bank / per-job approval enforcement.
        result.update(status="blocked_workflow",
                      reasons=["caller_answers_not_allowed_with_key"])
        return result

    def _required_empty(f, checked_radio_names):
        if not f.get("required") or f.get("type") in _SKIP_INPUT_TYPES:
            return False
        if f.get("type") == "file":
            return False  # uploads are handled via resume/cover paths
        if f.get("type") == "radio":
            return f.get("name") not in checked_radio_names
        if f.get("type") == "checkbox":
            return not f.get("checked")
        value = f.get("value")
        if isinstance(value, list):
            return not value
        text_value = str(value or "").strip()
        if f.get("type") in ("combobox", "select") and text_value in ("", "Select One"):
            return True
        return not text_value

    def _field_sig(fl):
        return [(f.get("type"), f.get("name") or "", f.get("id") or "",
                 f.get("label") or "") for f in fl]

    owned = page is None
    try:
        if owned:
            page = _PlaywrightPage(headless=headless, persistent=True)
        # Lever posting URLs navigate to the application form first; the
        # original posting URL is preserved for identity/reporting.
        result["posting_url"] = url
        form_url = application_form_url(url)
        page.open(form_url)
        result["url"] = getattr(page, "url", None) or form_url
        try:
            page.dismiss_banners()
        except Exception:
            pass
        # Login wall: sign in (or create + store the account) from the
        # credential vault before any form reads. Fake pages lack the
        # method and skip this entirely.
        signer = getattr(page, "ensure_signed_in", None)
        if callable(signer):
            try:
                signer()
            except Exception:
                pass
            try:
                page.dismiss_banners()
            except Exception:
                pass

        text = ""
        successful_total = 0
        last_assignments = []
        advanced_past_fill = False
        for step_index in range(8):
            result["steps"] = step_index + 1
            try:
                page.dismiss_banners()
            except Exception:
                pass
            text = page.text() or ""
            fields = page.fields() or []
            if not fields and step_index == 0 and callable(signer):
                # SPA landing pages may render the sign-in path after the
                # first read; retry sign-in once before declaring no form.
                try:
                    signer()
                except Exception:
                    pass
                try:
                    page.dismiss_banners()
                except Exception:
                    pass
                text = page.text() or ""
                fields = page.fields() or []
            if not fields:
                # A posting page (or any page) without an application form
                # must never be reported as filled.
                result.update(status="blocked_no_application_form",
                              reasons=["application_form_not_found"])
                return result
            try:
                challenge = bool(page.has_security_challenge())
            except Exception:
                challenge = False
            pauses = detect_pauses(text, fields, challenge=challenge)
            if pauses:
                result.update(status="paused", reasons=pauses)
                return result

            intended = dict(answers or {})
            if key:
                # Radio groups are addressed by their question (group_label),
                # not their per-option Yes/No texts.
                labels = [(f.get("group_label") or f.get("label")
                           or f.get("name") or "") for f in fields]
                intended = {
                    **intended_from_workflow(root, key, labels, skip_labels=intended.keys()),
                    **intended,
                }

            assignments, unresolved = match_fields(fields, intended)
            if unresolved and asker is not None:
                # Supervised run: ask the user each genuinely new required
                # question once, persist the answer (per-job confirmed),
                # and re-match with it before filling this step.
                asked_now = {}
                for label in list(unresolved):
                    try:
                        ans = asker(label)
                    except Exception:
                        ans = None
                    if ans is None:
                        continue
                    ans = str(ans).strip()
                    if not ans:
                        continue
                    asked_now[label] = ans
                    saved = False
                    if key:
                        try:
                            wf.save_question_answer(root, key, label, ans)
                            saved = bool(wf.confirm_question_for_job(
                                root, key, label, approve=True).get("ok"))
                        except Exception:
                            saved = False
                    result["asked_questions"].append(
                        {"label": label, "saved_in_answer_bank": saved})
                if asked_now:
                    intended.update(asked_now)
                    assignments, unresolved = match_fields(fields, intended)

            # Optional document uploads through native file inputs. Labelled
            # fields win; remaining unlabelled file inputs (Workday's hidden
            # upload) take resume first, then cover, by position.
            file_assignments = {}
            if resume_path or cover_path:
                file_fields = [f for f in fields if f.get("type") == "file"]
                assigned_file_indexes = set()
                for f in file_fields:
                    lab = _norm(f.get("label") or f.get("name") or "")
                    target = None
                    if resume_path and "resume" in lab:
                        target = resume_path
                    elif cover_path and "cover" in lab:
                        target = cover_path
                    if target:
                        file_assignments[f["index"]] = target
                        assigned_file_indexes.add(f["index"])
                        assignments.append({"kind": "file", "index": f["index"],
                                            "label": f.get("label"), "value": target})
                remaining_files = [f for f in file_fields
                                   if f["index"] not in assigned_file_indexes]
                for path in (resume_path, cover_path):
                    if path and remaining_files:
                        f = remaining_files.pop(0)
                        file_assignments[f["index"]] = path
                        assignments.append({"kind": "file", "index": f["index"],
                                            "label": f.get("label"), "value": path})
                unresolved = [
                    u for u in unresolved
                    if not any(_norm(a.get("label") or "") == _norm(u) for a in assignments)
                ]
            result["filled"].extend(a.get("label") for a in assignments)
            if unresolved:
                result["mandatory_checks"] = _mandatory_checks_payload(
                    [f"unresolved_required:{label}" for label in unresolved],
                    ["required_fields_not_all_filled_from_approved_answers"])
                result.update(status="paused", reasons=["unresolved_required"], unresolved=unresolved)
                return result

            fill_results = page.fill(assignments, files=file_assignments) or []
            fill_by_index = {
                r.get("index"): r for r in fill_results
                if isinstance(r, dict) and r.get("index") is not None
            }
            fields_after = page.fields() or []
            mismatches = verify_readback(assignments, fields_after)
            # Uploads are verified here, not by read-back: the fill result
            # must report the expected filename attached and settled.
            uploads = []
            upload_mismatches = []
            for a in assignments:
                if a.get("kind") != "file":
                    continue
                res = fill_by_index.get(a.get("index")) or {}
                expected_name = Path(str(a.get("value") or "")).name
                got_name = res.get("filename")
                settled_ok = (
                    bool(res.get("ok")) and res.get("settled") is True
                    and (res.get("existing") or not got_name
                         or str(got_name).casefold() == expected_name.casefold())
                    and (res.get("size") is None or int(res.get("size") or 0) > 0)
                )
                uploads.append({
                    "label": a.get("label"), "expected_filename": expected_name,
                    "filename": got_name, "size": res.get("size"),
                    "settled": res.get("settled"), "ok": settled_ok,
                    "existing": bool(res.get("existing")),
                    "error": res.get("error"),
                })
                if not settled_ok:
                    upload_mismatches.append({
                        "label": a.get("label"), "expected": expected_name,
                        "actual": got_name, "settled": res.get("settled"),
                        "error": res.get("error"),
                    })
            checked_radio_names = {
                f.get("name") for f in fields_after
                if f.get("type") == "radio" and f.get("checked") and f.get("name")
            }
            required_empty = []
            seen_radio_groups = set()
            for f in fields_after:
                if f.get("type") == "radio" and f.get("required"):
                    group = f.get("name") or f.get("label")
                    if group in seen_radio_groups:
                        continue
                    seen_radio_groups.add(group)
                if _required_empty(f, checked_radio_names):
                    required_empty.append(f.get("label") or f.get("name"))
            # Successful = actually verified assignments (read-back match
            # for fields; settled+filename-verified for uploads).
            fields_by_index = {f["index"]: f for f in fields_after}
            upload_ok_by_index = {
                a.get("index"): u["ok"] for a, u in zip(
                    [x for x in assignments if x.get("kind") == "file"], uploads)
            }
            successful_step = 0
            for a in assignments:
                if a.get("kind") == "file":
                    if upload_ok_by_index.get(a.get("index")):
                        successful_step += 1
                    continue
                ok, _actual = _actual_matches(a, fields_by_index, fields_after)
                res_index = a["indexes"][0] if a.get("kind") == "radio" and a.get("indexes") else a.get("index")
                res = fill_by_index.get(res_index)
                if ok and (res is None or res.get("ok")):
                    successful_step += 1
            result["verification"] = {
                "mismatches": mismatches, "required_empty": required_empty,
                "assignments": len(assignments),
                "attempted_assignments": len(assignments),
                "successful_assignments": successful_step,
                "cumulative_successful_assignments": successful_total + successful_step,
                "uploads": uploads,
            }
            if mismatches or required_empty or upload_mismatches:
                block_reasons = []
                if mismatches:
                    block_reasons.append("readback_mismatch")
                if required_empty:
                    block_reasons.append("required_empty")
                if upload_mismatches:
                    block_reasons.append("upload_incomplete")
                result["mandatory_checks"] = _mandatory_checks_payload(
                    [f"required_empty:{label}" for label in required_empty]
                    + [f"upload_incomplete:{item.get('label')}" for item in upload_mismatches],
                    [f"readback_mismatch:{item.get('label')}" for item in mismatches])
                result.update(status="blocked_mismatch",
                              mismatches=mismatches + upload_mismatches,
                              reasons=block_reasons)
                return result
            if assignments and successful_step == 0:
                # Zero verified assignments on a filled step (e.g. form
                # present but nothing matched) must never pass as filled.
                result.update(status="paused",
                              reasons=["no_successful_field_assignments"])
                return result
            successful_total += successful_step
            if assignments:
                last_assignments = list(assignments)

            # Advance multi-step wizards; stop when Submit is present on
            # this step, when there is no continue control (single-page
            # form), or when the step demonstrably did not change.
            has_submit = False
            hs = getattr(page, "has_submit_control", None)
            if callable(hs):
                try:
                    has_submit = bool(hs())
                except Exception:
                    has_submit = False
            if has_submit:
                break
            advancer = getattr(page, "advance_step", None)
            advanced = False
            if callable(advancer):
                try:
                    advanced = bool(advancer())
                except Exception:
                    advanced = False
            if not advanced:
                break
            advanced_past_fill = True
            try:
                raw_page = getattr(page, "_page", None)
                if raw_page is not None:
                    raw_page.wait_for_timeout(1500)
            except Exception:
                pass
            new_fields = page.fields() or []
            if _field_sig(new_fields) == _field_sig(fields):
                advanced_past_fill = False
                break

        assignments = last_assignments
        if successful_total == 0:
            result.update(status="paused",
                          reasons=["no_successful_field_assignments"])
            return result

        if expected_company or expected_title:
            identity_text = _norm((page.text() or "") + " " + (text or ""))
            if expected_company and _norm(expected_company) not in identity_text:
                result["mandatory_checks"] = _mandatory_checks_payload(
                    [], [f"employer_identity_mismatch:{expected_company}"])
                result.update(status="blocked_mismatch",
                              reasons=[f"employer_identity_mismatch:{expected_company}"])
                return result
            if expected_title and _norm(expected_title) not in identity_text:
                result["mandatory_checks"] = _mandatory_checks_payload(
                    [], [f"position_identity_mismatch:{expected_title}"])
                result.update(status="blocked_mismatch",
                              reasons=[f"position_identity_mismatch:{expected_title}"])
                return result

        if not submit:
            result.update(ok=True, status="filled_verified")
            return result

        # Final re-read. When the wizard advanced past the filled step
        # (e.g. onto a Review page with no inputs), the last step's clean
        # read-back stands and only the current page's required fields
        # are re-checked; otherwise the filled step is re-read unchanged.
        final_fields = page.fields() or []
        final_checked = {
            f.get("name") for f in final_fields
            if f.get("type") == "radio" and f.get("checked") and f.get("name")
        }
        final_required_empty = []
        final_seen_radio = set()
        for f in final_fields:
            if f.get("type") == "radio" and f.get("required"):
                group = f.get("name") or f.get("label")
                if group in final_seen_radio:
                    continue
                final_seen_radio.add(group)
            if _required_empty(f, final_checked):
                final_required_empty.append(f.get("label") or f.get("name"))
        if advanced_past_fill:
            final_mismatches = []
        else:
            final_mismatches = verify_readback(assignments, final_fields)
        if final_mismatches or final_required_empty:
            result["mandatory_checks"] = _mandatory_checks_payload(
                [f"required_empty:{label}" for label in final_required_empty],
                [f"readback_mismatch:{item.get('label')}" for item in final_mismatches]
                + (["form_changed_after_verification"] if final_mismatches else []))
            result.update(status="blocked_mismatch", mismatches=final_mismatches,
                          reasons=["form_changed_after_verification"]
                          if final_mismatches else ["required_empty_after_verification"])
            return result
        result["mandatory_checks"] = _mandatory_checks_payload([], [])
        if not result["mandatory_checks"]["pass"]:
            result.update(status="blocked_mismatch",
                          reasons=["mandatory_check_failed"])
            return result

        clicked = page.click_submit() or {}
        result["clicked_submit"] = bool(clicked.get("clicked"))
        if not result["clicked_submit"]:
            result.update(status="uncertain", reasons=["submit_control_not_found"])
            return result

        deadline = time.time() + max(0, confirm_timeout)
        confirmed_at = None
        snippet = ""
        while True:
            current = page.text() or ""
            match = _CONFIRM_RE.search(current)
            if match:
                confirmed_at = match.group(0)
                start = max(0, match.start() - 60)
                snippet = " ".join(current[start:match.end() + 120].split())
                break
            if time.time() >= deadline:
                break
            time.sleep(0.25)

        if screenshot_path:
            try:
                page.screenshot(screenshot_path)
            except Exception:
                pass

        if not confirmed_at:
            result.update(status="uncertain", confirmed=False,
                          reasons=["no_employer_confirmation_observed_no_retry"])
            return result

        result.update(ok=True, status="submitted", confirmed=True,
                      confirmation={"marker": confirmed_at, "snippet": snippet})
        if key:
            recorded = wf.record_submission(
                root, key, confirm=True,
                confirmation_file=screenshot_path if screenshot_path else None,
                note="automatic submission under standing authorization",
            )
            result["tracker"] = {
                "ok": recorded.get("ok"), "tracker_recorded": recorded.get("tracker_recorded"),
                "result": recorded.get("tracker"),
            }
            if not recorded.get("ok"):
                result["reasons"] = [f"record_submission_failed:{recorded.get('error')}"]
                result["ok"] = False
                result["status"] = "submitted_unrecorded"
            else:
                # Confirmed Applied only: archive the folder now that the
                # tracker row exists (workflow-Applied evidence trigger).
                try:
                    arch = wf.archive_applied_opportunities(root)
                    result["archive"] = {
                        "ok": bool(arch.get("ok")), "moved": arch.get("moved"),
                        "conflicts": arch.get("conflicts"),
                    }
                except Exception as error:
                    result["archive"] = {"ok": False,
                                         "error": f"{type(error).__name__}: {error}"}
        return result
    except Exception as error:  # never convert an exception into a submission
        result.update(status="error", reasons=[f"{type(error).__name__}: {error}"])
        return result
    finally:
        if owned and page is not None:
            keep = keep_open and result.get("status") not in (
                "submitted", "submitted_unrecorded")
            if keep:
                result["browser_open"] = True
            else:
                try:
                    page.close()
                except Exception:
                    pass
