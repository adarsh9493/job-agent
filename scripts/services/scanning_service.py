"""Scan approved company career boards using the existing `fresh_scan` adapters.

No network work happens on import. Discovery uses only the approved company list from
`preferences_service.approved_companies`; companies without a scanner adapter are reported as
unsearched rather than silently skipped, and a failure on one company never stops the others.
"""
from __future__ import annotations

import re
import sys
import threading
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
_SCAN = Path(__file__).resolve().parents[1] / "scan"
for _entry in (str(_RUNTIME), str(_SCAN)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from . import preferences_service  # noqa: E402


def _fresh_scan():
    import fresh_scan  # noqa: E402
    return fresh_scan


def _company_key(name: str) -> str:
    try:
        from sweep import key as sweep_key  # noqa: E402
        return sweep_key(name)
    except Exception:
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _describe(spec: dict) -> str:
    label = str(spec.get("type") or "board")
    target = (spec.get("token") or spec.get("host") or spec.get("base")
              or spec.get("org") or "")
    return f"{label}:{target}" if target else label


def adapter_info(company: str, scanner=None) -> dict:
    """Return scanner adapter metadata for one approved company without network calls."""
    module = scanner or _fresh_scan()
    key = _company_key(company)
    specs = list(module.BOARDS.get(key, [])) + list(module.BOARD_FIXES.get(key, []))
    return {
        "company": company,
        "company_key": key,
        "adapter": _describe(specs[0]) if specs else "",
        "supported": bool(specs),
        "spec_count": len(specs),
    }


def company_scanner_info(root=None, companies=None, scanner=None) -> list[dict]:
    """Scanner adapter availability for the approved company list (no network calls)."""
    names = (list(companies) if companies is not None
             else preferences_service.approved_companies(root))
    return [adapter_info(name, scanner=scanner) for name in names]


def scan_approved_companies(root=None, companies=None, *, fetcher=None,
                            scanner=None, max_workers: int = 4) -> dict:
    """Fetch postings for each approved company using the existing board adapters.

    ``fetcher(spec)`` may be injected for offline tests and must behave like
    ``fresh_scan.fetch_board``: return a list of posting dicts or ``None`` when unreachable.
    """
    module = scanner or _fresh_scan()
    names = (list(companies) if companies is not None
             else preferences_service.approved_companies(root))
    fetch = fetcher or module.fetch_board

    def scan_one(company: str):
        info = adapter_info(company, scanner=module)
        key = info["company_key"]
        specs = list(module.BOARDS.get(key, [])) + list(module.BOARD_FIXES.get(key, []))
        record = {
            "company": company,
            "company_key": key,
            "adapter": info["adapter"],
            "status": "",
            "posting_count": 0,
            "message": "",
        }
        if not specs:
            record["status"] = "unscanned"
            record["message"] = ("no automated scanner adapter; search the official careers "
                                 "portal manually")
            return record, []
        errors: list[str] = []
        for spec in specs:
            try:
                jobs = fetch(spec)
            except Exception as error:  # one board failing never stops the scan
                errors.append(f"{_describe(spec)}: {error}")
                continue
            if jobs is None:
                errors.append(f"{_describe(spec)} unreachable")
                continue
            postings = []
            for job in jobs or []:
                if not isinstance(job, dict):
                    continue
                item = dict(job)
                item["company"] = company
                item["source"] = f"fresh_scan:{spec.get('type', 'board')}"
                postings.append(item)
            record.update({
                "status": "scanned",
                "adapter": _describe(spec),
                "posting_count": len(postings),
            })
            return record, postings
        record["status"] = "unreachable"
        record["message"] = "; ".join(errors) or "board unreachable"
        return record, []

    if max_workers and len(names) > 1:
        workers = max(1, min(int(max_workers), len(names)))
        results: list = [None] * len(names)
        cursor = [0]
        lock = threading.Lock()

        def work():
            while True:
                with lock:
                    if cursor[0] >= len(names):
                        return
                    position = cursor[0]
                    cursor[0] += 1
                try:
                    results[position] = scan_one(names[position])
                except Exception as error:
                    results[position] = ({
                        "company": names[position],
                        "company_key": _company_key(names[position]),
                        "adapter": "",
                        "status": "unreachable",
                        "posting_count": 0,
                        "message": f"scan failed: {error}",
                    }, [])

        threads = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    else:
        results = [scan_one(name) for name in names]

    records: list[dict] = []
    postings: list[dict] = []
    for record, items in results:
        records.append(record)
        postings.extend(items)

    warnings: list[str] = []
    for record in records:
        if record["status"] == "unscanned":
            warnings.append(f"{record['company']}: no automated scanner adapter; not searched")
        elif record["status"] == "unreachable":
            warnings.append(f"{record['company']}: board unreachable ({record['message']})")

    scanned = sum(1 for record in records if record["status"] == "scanned")
    unscanned = sum(1 for record in records if record["status"] == "unscanned")
    failed = sum(1 for record in records if record["status"] == "unreachable")
    if not names:
        status = "empty"
    elif scanned and not failed and not unscanned:
        status = "success"
    elif scanned:
        status = "partial"
    elif failed:
        status = "error"
    else:
        status = "empty"
    return {
        "ok": True,
        "status": status,
        "postings": postings,
        "companies": records,
        "approved_company_count": len(names),
        "scanned_count": scanned,
        "unscanned_count": unscanned,
        "failed_count": failed,
        "posting_count": len(postings),
        "warnings": warnings,
    }
