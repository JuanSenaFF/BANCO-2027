"""Official job-source adapters and provenance rules for BANCO 2027.

LinkedIn is useful for discovery, but an employer career page or a public ATS
feed is the stronger source of truth.  This module keeps that distinction out
of the collector's parsing code and makes source preference deterministic.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

from company_policy import COMPANIES, company_identity, same_company_name


@dataclass(frozen=True)
class Board:
    company: str
    provider: str
    token: str
    region: str = "global"


# Only boards verified against their public endpoint are enabled.  Adding a
# company is data-only: no collector change is required.
OFFICIAL_BOARDS = (
    Board("Stone", "greenhouse", "stone"),
    Board("Banco Inter", "greenhouse", "inter"),
    Board("Getnet", "greenhouse", "getnet"),
    Board("Nubank", "ashby", "nubank"),
    Board("Pismo", "lever", "pismo"),
    Board("BTG Pactual", "greenhouse", "btgpactual"),
    Board("XP", "greenhouse", "xpinc"),
    Board("C6 Bank", "greenhouse", "c6bank"),
    Board("EBANX", "greenhouse", "ebanx"),
    Board("Neon", "lever", "neon"),
    Board("CloudWalk", "lever", "cloudwalk"),
    Board("Banco BV", "lever", "bv"),
    Board("Banco PAN", "greenhouse", "bancopan"),
)


@dataclass(frozen=True)
class SourceConfig:
    company: str
    provider: str
    careers_url: str | None
    board_token: str | None
    discovery_strategy: str
    validation_strategy: str


_KNOWN_SOURCES = {
    company_identity(board.company): SourceConfig(
        board.company, board.provider, (
            f"https://jobs.ashbyhq.com/{board.token}" if board.provider == "ashby" else
            f"https://jobs.lever.co/{board.token}" if board.provider == "lever" else
            f"https://boards.greenhouse.io/{board.token}"),
        board.token, "public_ats_feed", "public_ats_feed")
    for board in OFFICIAL_BOARDS
}
_KNOWN_SOURCES.update({
    company_identity("Itaú"): SourceConfig("Itaú", "gupy", "https://vemproitau.gupy.io/", "vemproitau", "public_board", "jobposting_page"),
    company_identity("Bradesco"): SourceConfig("Bradesco", "company", "https://bradesco.csod.com/ux/ats/careersite/1/home?c=bradesco", None, "public_ats_discovery", "jobposting_page"),
    company_identity("Mercado Pago"): SourceConfig("Mercado Pago", "company", "https://mercadolibre.eightfold.ai/careers", None, "public_ats_discovery", "jobposting_page"),
    company_identity("Santander"): SourceConfig("Santander", "company", "https://santander.wd3.myworkdayjobs.com/pt-BR/SantanderCareers", None, "workday_public_search", "workday_public_detail"),
    company_identity("Google"): SourceConfig("Google", "company", "https://www.google.com/about/careers/applications/jobs/results/", None, "public_search", "public_careers_page"),
    company_identity("Microsoft"): SourceConfig("Microsoft", "company", "https://careers.microsoft.com/v2/global/en/locations/sao-paulo.html", None, "public_location_list", "public_location_list"),
    company_identity("FitBank"): SourceConfig("FitBank", "company", "https://atracaodetalentos.totvs.app/fits/extended", None, "public_board", "jobposting_page"),
    company_identity("PagBank"): SourceConfig("PagBank", "gupy", "https://pagseguro.gupy.io/", "pagseguro", "public_board", "jobposting_page"),
    company_identity("Sicredi"): SourceConfig("Sicredi", "gupy", "https://sicredi.gupy.io/", "sicredi", "public_board", "jobposting_page"),
    company_identity("PicPay"): SourceConfig("PicPay", "gupy", "https://picpay.gupy.io/", "picpay", "public_board", "jobposting_page"),
})
for _company, _token in (
    ("ANBIMA", "anbima"), ("Grupo Bancorbrás", "bancorbras"),
    ("Via Certa Promotora", "acertapromotora"), ("Banco BMG", "bancobmg"),
    ("Núclea", "nuclea"), ("Sicoob", "sicoob"),
    ("Asaas", "asaas"), ("Creditas", "creditas"),
    ("Safra", "venhasersafra"), ("Banco ABC Brasil", "abcbrasil"),
    ("Genial Investimentos", "genial"), ("Banco Mercantil", "mercantil"),
    ("Daycoval", "daycoval-tech"), ("Digio", "digio"), ("Conta Simples", "contasimples"),
):
    _KNOWN_SOURCES[company_identity(_company)] = SourceConfig(
        _company, "gupy", f"https://{_token}.gupy.io/", _token, "public_board", "jobposting_page")


def official_source_catalog() -> tuple[SourceConfig, ...]:
    """Expose coverage gaps explicitly; unverified portals are not called active."""
    return tuple(_KNOWN_SOURCES.get(company_identity(company.name), SourceConfig(
        company.name, "unconfigured", None, None, "not_configured", "not_configured"))
        for company in COMPANIES)


def source_for_company(company: str) -> SourceConfig | None:
    return _KNOWN_SOURCES.get(company_identity(company))


PROVIDER_LABELS = {
    "company": "Página oficial",
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "gupy": "Gupy",
    "jobposting": "Página oficial",
    "linkedin": "LinkedIn",
    "aggregator": "Agregador",
    "unknown": "Fonte não classificada",
}

PROVIDER_PRIORITY = {
    "company": 5,
    "greenhouse": 4,
    "lever": 4,
    "ashby": 4,
    "gupy": 4,
    "jobposting": 3,
    "linkedin": 1,
    "aggregator": 0,
    "unknown": 0,
}

OFFICIAL_COMPANY_HOSTS = {
    "carreiras.itau.com.br",
    "bradesco.csod.com",
    "bradesco.inhire.app",
    "mercadolibre.eightfold.ai",
    "santander-brasil.interviewhr.com",
    "fitbank.vagas.solides.com.br",
    "santander.wd3.myworkdayjobs.com",
}


def _norm(value: Any) -> str:
    value = unicodedata.normalize("NFD", str(value or ""))
    value = "".join(c for c in value if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def provider_for_url(url: str, *, structured: bool = False) -> str:
    host = (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")
    def is_domain(domain: str) -> bool:
        return host == domain or host.endswith("." + domain)

    if host in OFFICIAL_COMPANY_HOSTS:
        return "company"
    if host == "apply.careers.microsoft.com" and re.fullmatch(r"/careers/job/\d+/?", urlparse(url).path):
        return "company"
    if host == "atracaodetalentos.totvs.app" and re.fullmatch(r"/fits/\d+/[^/]+/?", urlparse(url).path):
        return "company"
    if host in {"google.com", "www.google.com"} and urlparse(str(url or "")).path.startswith("/about/careers/applications/jobs/results/"):
        return "company"
    if is_domain("linkedin.com"):
        return "linkedin"
    if is_domain("greenhouse.io") and host.split(".", 1)[0] in {"boards", "job-boards"}:
        return "greenhouse"
    if host in {"api.lever.co", "api.eu.lever.co", "jobs.lever.co", "jobs.eu.lever.co"}:
        return "lever"
    if host in {"api.ashbyhq.com", "jobs.ashbyhq.com"}:
        return "ashby"
    if is_domain("gupy.io"):
        return "gupy"
    if host in {"remotar.com.br", "querovagastech.com.br"}:
        return "aggregator"
    if structured and host:
        return "jobposting"
    return "unknown"


def source_metadata(url: str, *, structured: bool = False) -> dict[str, Any]:
    provider = provider_for_url(url, structured=structured)
    priority = PROVIDER_PRIORITY[provider]
    return {
        "name": PROVIDER_LABELS[provider],
        "provider": provider,
        "official": priority >= 3,
        "priority": priority,
    }


def source_priority(job: dict) -> int:
    explicit = job.get("sourcePriority")
    if isinstance(explicit, int):
        return explicit
    return source_metadata(
        job.get("source", ""),
        structured=bool(job.get("sourceStructured")),
    )["priority"]


def prefer_source(candidate: dict, current: dict) -> bool:
    """Return True when candidate is a stronger source for the same posting."""
    candidate_rank = source_priority(candidate)
    current_rank = source_priority(current)
    if candidate_rank != current_rank:
        return candidate_rank > current_rank
    candidate_verified = bool(candidate.get("lastVerifiedAt"))
    current_verified = bool(current.get("lastVerifiedAt"))
    return candidate_verified and not current_verified


def same_posting(a: dict, b: dict, requirement_similarity: Callable[[list[str], list[str]], float]) -> bool:
    """Conservative cross-source identity match used only for source promotion."""
    if not same_company(a, b):
        return False
    title_aliases = {"jr": "junior", "eng": "engineer", "dev": "developer"}
    title_a = {title_aliases.get(token, token) for token in _norm(a.get("role")).split()}
    title_b = {title_aliases.get(token, token) for token in _norm(b.get("role")).split()}
    title_score = len(title_a & title_b) / len(title_a | title_b) if title_a and title_b else 0
    req_score = requirement_similarity(a.get("requirements", []), b.get("requirements", []))
    return title_score >= 0.72 and req_score >= 0.45


def same_company(a: dict, b: dict) -> bool:
    """Return whether two records refer to the same employer, including known aliases."""
    return same_company_name(a.get("company", ""), b.get("company", ""))


def merge_source_records(*jobs: dict) -> list[dict]:
    """Preserve source lineage while keeping the preferred URL first."""
    by_url: dict[str, dict] = {}
    for job in jobs:
        candidates = list(job.get("sources") or [])
        if job.get("source"):
            meta = source_metadata(
                job["source"],
                structured=bool(job.get("sourceStructured")),
            )
            candidates.append({
                "url": job["source"],
                "name": job.get("sourceName") or meta["name"],
                "provider": job.get("sourceProvider") or meta["provider"],
                "official": job.get("sourceOfficial", meta["official"]),
                "priority": job.get("sourcePriority", meta["priority"]),
            })
        for record in candidates:
            url = str(record.get("url") or "").strip()
            if not url:
                continue
            previous = by_url.get(url, {})
            by_url[url] = {**previous, **record, "url": url}
    return sorted(by_url.values(), key=lambda x: (-int(x.get("priority", 0)), x["url"]))


def _location(name: str | None) -> dict:
    return {"address": {"addressLocality": name}} if name else {}


def _greenhouse(board: Board, payload: Any) -> Iterable[dict]:
    for job in (payload or {}).get("jobs", []):
        url = job.get("absolute_url")
        if not url:
            continue
        yield {
            "url": url,
            "posting": {
                "@type": "JobPosting",
                "title": job.get("title"),
                "description": html.unescape(str(job.get("content") or "")),
                "hiringOrganization": {"name": board.company},
                "jobLocation": _location((job.get("location") or {}).get("name")),
                "datePosted": job.get("first_published") or job.get("updated_at"),
                "validThrough": job.get("application_deadline"),
            },
        }


def _lever(board: Board, payload: Any) -> Iterable[dict]:
    for job in payload if isinstance(payload, list) else []:
        url = job.get("hostedUrl")
        if not url:
            continue
        categories = job.get("categories") or {}
        workplace = job.get("workplaceType")
        sections = ''.join(f'<h2>{html.escape(str(section.get("text") or ""))}</h2>{section.get("content") or ""}'
                           for section in job.get("lists", []) if isinstance(section, dict))
        yield {
            "url": url,
            "posting": {
                "@type": "JobPosting",
                "title": job.get("text"),
                "description": (job.get("description") or job.get("descriptionPlain") or "") + sections + (job.get("additional") or ""),
                "hiringOrganization": {"name": board.company},
                "jobLocation": _location(categories.get("location")),
                "jobLocationType": "TELECOMMUTE" if workplace == "remote" else None,
            },
        }


def _ashby(board: Board, payload: Any) -> Iterable[dict]:
    for job in (payload or {}).get("jobs", []):
        url = job.get("jobUrl")
        if not url:
            continue
        yield {
            "url": url,
            "posting": {
                "@type": "JobPosting",
                "title": job.get("title"),
                "description": job.get("descriptionHtml") or job.get("descriptionPlain") or "",
                "hiringOrganization": {"name": board.company},
                "jobLocation": _location(job.get("location")),
                "jobLocationType": "TELECOMMUTE" if job.get("isRemote") else None,
                "datePosted": job.get("publishedAt"),
            },
        }


def board_endpoint(board: Board) -> str:
    if board.provider == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{board.token}/jobs?content=true"
    if board.provider == "lever":
        host = "api.eu.lever.co" if board.region == "eu" else "api.lever.co"
        return f"https://{host}/v0/postings/{board.token}?mode=json"
    if board.provider == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{board.token}"
    raise ValueError(f"Provedor oficial não suportado: {board.provider}")


ADAPTERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def collect_official_postings(
    fetch_json: Callable[[str], Any],
    boards: Iterable[Board] = OFFICIAL_BOARDS,
) -> tuple[list[dict], dict]:
    """Fetch enabled public ATS boards and return normalized posting candidates."""
    candidates: list[dict] = []
    stats = Counter()
    errors: list[dict] = []
    for board in boards:
        endpoint = board_endpoint(board)
        try:
            payload = fetch_json(endpoint)
            rows = list(ADAPTERS[board.provider](board, payload))
            for row in rows:
                row.update({
                    "company": board.company,
                    "provider": board.provider,
                    "sourceName": PROVIDER_LABELS[board.provider],
                    "sourceOfficial": True,
                    "sourcePriority": PROVIDER_PRIORITY[board.provider],
                    "sourceStructured": True,
                })
            candidates.extend(rows)
            stats[board.provider] += len(rows)
            stats["boards_ok"] += 1
            stats["official"] += len(rows)
        except Exception as exc:
            stats["boards_failed"] += 1
            errors.append({"company": board.company, "provider": board.provider, "error": type(exc).__name__})
    return candidates, {"counts": dict(stats), "errors": errors}
