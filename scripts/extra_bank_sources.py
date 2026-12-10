"""Bounded discovery for public employer career sites.

The listing is evidence of discovery only. A missing detail must never be
treated as a confirmed vacancy or as proof that an existing job closed.
"""
from __future__ import annotations

import html
import re
import time
import unicodedata
from urllib.parse import quote, urlparse

import requests

CSOD_HOST = "https://bradesco.csod.com"
INHIRE_HOST = "https://api.inhire.app"
MELI_HOST = "https://mercadolibre.eightfold.ai"
PAGE_SIZE = 25
MAX_PAGES = 24
CSOD_SITES = (1, 3, 13)


def slug(value):
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return re.sub(r"[^a-z0-9]+", "-", normalized.encode("ascii", "ignore").decode().lower()).strip("-") or "vaga"


def csod_rows(payload, site):
    rows = payload.get("data", {}).get("requisitions")
    if not isinstance(rows, list):
        raise ValueError("unexpected Cornerstone response")
    out = []
    for row in rows:
        rid = str(row.get("requisitionId") or "")
        title = html.unescape(str(row.get("displayJobTitle") or "")).strip()
        if not re.fullmatch(r"\d+", rid) or not title:
            continue
        out.append({"url": f"{CSOD_HOST}/ux/ats/careersite/{site}/home/requisition/{rid}?c=bradesco",
                    "company": "Bradesco", "title": title})
    return out


def inhire_rows(payload):
    rows = payload.get("jobsPage")
    if not isinstance(rows, list):
        raise ValueError("unexpected Inhire response")
    out = []
    for row in rows:
        rid = str(row.get("jobId") or "")
        title = str(row.get("displayName") or "").strip()
        if row.get("status") != "published" or not re.fullmatch(r"[a-zA-Z0-9-]+", rid) or not title:
            continue
        out.append({"url": f"https://bradesco.inhire.app/vagas/{rid}/{slug(title)}",
                    "company": "Bradesco", "title": title})
    return out


def meli_rows(payload):
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("positions"), list):
        raise ValueError("unexpected Eightfold response")
    out = []
    for row in data["positions"]:
        rid = str(row.get("id") or row.get("positionId") or "")
        title = str(row.get("name") or row.get("title") or "").strip()
        if re.fullmatch(r"\d+", rid) and title:
            out.append({"url": f"{MELI_HOST}/careers/job/{rid}", "company": "Mercado Pago", "title": title})
    return out


def _checked(response):
    # Do not follow redirects with anonymous bootstrap credentials.
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response


def _csod(session, site, timeout):
    home = f"{CSOD_HOST}/ux/ats/careersite/{site}/home?c=bradesco"
    response = _checked(session.get(home, timeout=timeout, allow_redirects=False))
    match = re.search(r'"token"\s*:\s*"([A-Za-z0-9._-]+)"', response.text)
    if not match:
        raise ValueError("public bootstrap token missing")
    rows, total = [], None
    for page in range(1, MAX_PAGES + 1):
        payload = _checked(session.post(
            f"{CSOD_HOST}/services/x/career-site/v1/search",
            headers={"Authorization": "Bearer " + match.group(1), "Accept": "application/json"},
            json={"careerSiteId": site, "careerSitePageId": site, "pageNumber": page,
                  "pageSize": PAGE_SIZE, "cultureId": 1, "cultureName": "en-US", "searchText": "",
                  "states": [], "countryCodes": [], "cities": [], "placeID": "", "radius": None,
                  "postingsWithinDays": None, "customFieldCheckboxKeys": [],
                  "customFieldDropdowns": [], "customFieldRadios": []},
            timeout=timeout, allow_redirects=False)).json()
        page_rows = csod_rows(payload, site)
        raw = payload["data"]["requisitions"]
        total = payload["data"].get("totalCount", total)
        rows.extend(page_rows)
        if not raw or (isinstance(total, int) and page * PAGE_SIZE >= total) or (total is None and len(raw) < PAGE_SIZE):
            return rows, "ok"
        time.sleep(.2)
    return rows, "incomplete"


def _inhire(session, timeout):
    payload = _checked(session.get(f"{INHIRE_HOST}/job-posts/public/pages",
        headers={"X-Tenant": "bradesco", "Accept": "application/json"},
        timeout=timeout, allow_redirects=False)).json()
    return inhire_rows(payload), "ok"


def _meli(session, timeout):
    rows, seen = [], set()
    for page in range(MAX_PAGES):
        payload = _checked(session.get(f"{MELI_HOST}/api/pcsx/search",
            params={"domain": "mercadolibre.com", "location": "Brazil", "start": page * 10},
            headers={"Accept": "application/json"}, timeout=timeout, allow_redirects=False)).json()
        page_rows = meli_rows(payload)
        raw = payload["data"]["positions"]
        fresh = [row for row in page_rows if row["url"] not in seen]
        if raw and not fresh:
            return rows, "incomplete"
        seen.update(row["url"] for row in fresh)
        rows.extend(fresh)
        total = payload["data"].get("count")
        if not raw or (isinstance(total, int) and len(rows) >= total) or len(raw) < 10:
            return rows, "ok"
        time.sleep(.2)
    return rows, "incomplete"


def discover_extra(timeout=12, session_factory=requests.Session):
    """Return public URLs and independent per-board health; errors never mean zero jobs."""
    out, health = {}, []
    targets = [(f"bradesco-csod-{site}", "Bradesco", lambda s, site=site: _csod(s, site, timeout))
               for site in CSOD_SITES]
    targets += [("bradesco-inhire", "Bradesco", lambda s: _inhire(s, timeout)),
                ("meli-eightfold", "Mercado Pago", lambda s: _meli(s, timeout))]
    for key, company, collector in targets:
        try:
            with session_factory() as session:
                rows, status = collector(session)
            for row in rows:
                out[row["url"]] = row
            health.append({"board": key, "company": company, "status": status, "discovered": len(rows)})
        except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError) as exc:
            # Never print anonymous tokens, cookies or response bodies.
            health.append({"board": key, "company": company, "status": "fetch_failed",
                           "discovered": 0, "error": str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith("HTTP ") else type(exc).__name__})
    return out, health
