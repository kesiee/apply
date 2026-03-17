#!/usr/bin/env python3
"""
update_companies.py — Discover new companies from VC portfolio pages and
add them to the companies/ folder (one YAML file per company).

Sources:
  - Y Combinator company directory
  - a16z portfolio
  - Sequoia portfolio
  - Bessemer portfolio
  - GV portfolio

Usage:
    python update_companies.py
"""
from __future__ import annotations

import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
import yaml
from bs4 import BeautifulSoup
from loguru import logger
from rich.console import Console

console = Console()

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_ATS_PATTERNS = {
    "greenhouse": [r"boards\.greenhouse\.io", r"greenhouse\.io"],
    "lever": [r"jobs\.lever\.co", r"lever\.co/postings"],
    "ashby": [r"jobs\.ashbyhq\.com", r"ashbyhq\.com"],
    "workday": [r"myworkdayjobs\.com", r"workday\.com"],
    "smartrecruiters": [r"smartrecruiters\.com"],
    "icims": [r"icims\.com"],
    "taleo": [r"taleo\.net"],
    "bamboohr": [r"bamboohr\.com"],
    "rippling": [r"rippling\.com/jobs"],
}

_CAREER_SUFFIXES = ["/careers", "/jobs", "/join", "/openings", "/positions", "/work-with-us"]


def run_update(cfg=None):
    """Entry point called from main.py or run standalone."""
    from src.config import load_config
    if cfg is None:
        cfg = load_config()

    log_path = Path(cfg.company_updates_log)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger.add(log_path, level="INFO", rotation="5 MB", retention="30 days",
               format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}")

    console.rule("[bold blue]Company List Updater")

    companies_dir = Path("companies")
    existing = _load_companies(companies_dir)
    existing_names_lower = {c["name"].lower() for c in existing}

    new_companies = []

    sources = [
        ("Y Combinator", _scrape_yc),
        ("a16z", _scrape_a16z),
        ("Sequoia", _scrape_sequoia),
        ("Bessemer", _scrape_bessemer),
        ("GV", _scrape_gv),
    ]

    for source_name, scrape_fn in sources:
        console.print(f"[cyan]Scraping {source_name}...[/cyan]")
        try:
            candidates = scrape_fn()
            for c in candidates:
                if c["name"].lower() not in existing_names_lower:
                    new_companies.append(c)
                    existing_names_lower.add(c["name"].lower())
                    logger.info(f"NEW company found via {source_name}: {c['name']}")
        except Exception as e:
            logger.warning(f"Could not scrape {source_name}: {e}")
        time.sleep(2)

    if not new_companies:
        console.print("[green]No new companies discovered.[/green]")
        return

    # Auto-detect career pages + ATS for new companies
    console.print(f"\n[cyan]Auto-detecting career pages for {len(new_companies)} new companies...[/cyan]")
    for c in new_companies:
        if not c.get("career_url"):
            url = _find_career_page(c["name"], c.get("website", ""))
            c["career_url"] = url or ""
        if c.get("career_url"):
            ats, slug = _detect_ats(c["career_url"])
            c["ats"] = ats
            c["ats_slug"] = slug

    # Save updated list
    existing.extend(new_companies)
    _save_companies(companies_dir, existing)

    console.print(f"\n[bold green]Added {len(new_companies)} new company/companies to companies/[/bold green]")
    for c in new_companies:
        console.print(f"  + {c['name']} ({c.get('ats', 'custom')}) — {c.get('career_url', 'no URL')}")


def _load_companies(folder: Path) -> list:
    """Load all *.yaml files from the companies/ directory."""
    if not folder.exists():
        return []
    companies = []
    for f in sorted(folder.glob("*.yaml")):
        with open(f) as fh:
            data = yaml.safe_load(fh) or {}
        if data and isinstance(data, dict) and data.get("name"):
            companies.append(data)
    return companies


def _save_companies(folder: Path, companies: list) -> None:
    """Write each company to its own YAML file. Skips files that already exist."""
    folder.mkdir(parents=True, exist_ok=True)
    for c in companies:
        slug = _slugify(c.get("name", "unknown"))
        file_path = folder / f"{slug}.yaml"
        if not file_path.exists():
            with open(file_path, "w") as f:
                yaml.dump(c, f, default_flow_style=False, allow_unicode=True, sort_keys=False)


def _get(url: str, timeout: int = 15) -> Optional[requests.Response]:
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=timeout, allow_redirects=True)
        if resp.ok:
            return resp
    except Exception as e:
        logger.debug(f"GET {url} failed: {e}")
    return None


# ---------------------------------------------------------------------------
# Source scrapers
# ---------------------------------------------------------------------------

def _scrape_yc() -> list:
    """Scrape Y Combinator company directory for recently funded startups."""
    results = []
    # YC has a public companies page with filtering
    # We use the search/filter endpoint for recent batches
    url = "https://www.ycombinator.com/companies?batch=W25&batch=S24&batch=W24"
    resp = _get(url)
    if not resp:
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    # YC renders via React; try to find JSON data embedded in the page
    scripts = soup.find_all("script", {"type": "application/json"})
    for script in scripts:
        try:
            import json
            data = json.loads(script.string or "")
            companies = _extract_yc_from_json(data)
            if companies:
                results.extend(companies)
                return results
        except Exception:
            continue

    # Fallback: parse company cards from HTML
    cards = soup.select("a[class*='company']") or soup.select("[data-test='company-card']")
    for card in cards[:100]:
        name = card.get_text(strip=True)[:100]
        href = card.get("href", "")
        if name and href:
            results.append(_make_company(name, website=f"https://www.ycombinator.com{href}",
                                         size_tier="Startup", industry=["Tech"]))
    return results


def _extract_yc_from_json(data) -> list:
    """Try to find company entries in YC's embedded JSON."""
    results = []
    if isinstance(data, dict):
        for val in data.values():
            r = _extract_yc_from_json(val)
            results.extend(r)
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and "name" in item and ("url" in item or "website" in item):
                name = item.get("name", "")
                website = item.get("website") or item.get("url", "")
                if name:
                    results.append(_make_company(name, website=website, size_tier="Startup",
                                                  industry=_infer_industry(item.get("description", ""))))
            else:
                r = _extract_yc_from_json(item)
                results.extend(r)
    return results


def _scrape_a16z() -> list:
    """Scrape a16z portfolio page."""
    results = []
    resp = _get("https://a16z.com/portfolio/")
    if not resp:
        return []
    soup = BeautifulSoup(resp.text, "lxml")
    for link in soup.select("a[href]"):
        text = link.get_text(strip=True)
        href = link.get("href", "")
        if not text or len(text) < 2 or len(text) > 60:
            continue
        if "a16z.com" in href or not text[0].isupper():
            continue
        # Filter obvious non-company links
        if any(kw in text.lower() for kw in ["portfolio", "team", "blog", "fund", "about"]):
            continue
        results.append(_make_company(text, website=href, size_tier="Mid", industry=["Tech"]))
    return results[:100]


def _scrape_sequoia() -> list:
    """Scrape Sequoia portfolio."""
    results = []
    resp = _get("https://www.sequoiacap.com/companies/")
    if not resp:
        return []
    soup = BeautifulSoup(resp.text, "lxml")
    for card in soup.select("[class*='company'], [class*='portfolio']"):
        name_el = card.select_one("h2, h3, [class*='name']")
        if not name_el:
            continue
        name = name_el.get_text(strip=True)
        link_el = card.select_one("a[href]")
        website = link_el.get("href", "") if link_el else ""
        if name:
            results.append(_make_company(name, website=website, size_tier="Mid", industry=["Tech"]))
    return results[:100]


def _scrape_bessemer() -> list:
    """Scrape Bessemer Venture Partners portfolio."""
    results = []
    resp = _get("https://www.bvp.com/portfolio")
    if not resp:
        return []
    soup = BeautifulSoup(resp.text, "lxml")
    for card in soup.select("[class*='portfolio'], [class*='company']"):
        name_el = card.select_one("h2, h3, h4, [class*='name']")
        if not name_el:
            continue
        name = name_el.get_text(strip=True)
        link_el = card.select_one("a[href]")
        website = link_el.get("href", "") if link_el else ""
        if name and len(name) > 1:
            results.append(_make_company(name, website=website, size_tier="Mid", industry=["Tech"]))
    return results[:100]


def _scrape_gv() -> list:
    """Scrape GV (Google Ventures) portfolio."""
    results = []
    resp = _get("https://www.gv.com/portfolio/")
    if not resp:
        return []
    soup = BeautifulSoup(resp.text, "lxml")
    for card in soup.select("[class*='portfolio'], [class*='company'], article"):
        name_el = card.select_one("h2, h3, [class*='name'], [class*='title']")
        if not name_el:
            continue
        name = name_el.get_text(strip=True)
        link_el = card.select_one("a[href*='http']")
        website = link_el.get("href", "") if link_el else ""
        if name and 1 < len(name) < 80:
            results.append(_make_company(name, website=website, size_tier="Startup", industry=["Tech"]))
    return results[:100]


# ---------------------------------------------------------------------------
# Career page detection
# ---------------------------------------------------------------------------

def _find_career_page(company_name: str, website: str) -> Optional[str]:
    """Try common career page paths on the company's website."""
    base = website.rstrip("/") if website else _guess_domain(company_name)
    if not base:
        return None

    for suffix in _CAREER_SUFFIXES:
        url = base + suffix
        try:
            resp = requests.head(url, headers=_HEADERS, timeout=8, allow_redirects=True)
            if resp.ok:
                logger.debug(f"Career page found: {url}")
                return resp.url  # final URL after redirects
        except Exception:
            continue
        time.sleep(0.3)

    # Try Greenhouse / Lever / Ashby directly
    slug = _slugify(company_name)
    for ats_url in [
        f"https://boards.greenhouse.io/{slug}",
        f"https://jobs.lever.co/{slug}",
        f"https://jobs.ashbyhq.com/{slug}",
    ]:
        try:
            resp = requests.head(ats_url, headers=_HEADERS, timeout=8, allow_redirects=True)
            if resp.ok:
                return ats_url
        except Exception:
            pass
        time.sleep(0.3)

    return None


def _detect_ats(career_url: str) -> tuple[str, str]:
    """Detect ATS platform and slug from a career URL."""
    for ats, patterns in _ATS_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, career_url, re.IGNORECASE):
                slug = _extract_slug(career_url, ats)
                return ats, slug
    return "custom", ""


def _extract_slug(url: str, ats: str) -> str:
    patterns = {
        "greenhouse": r"boards\.greenhouse\.io/([^/?#]+)",
        "lever": r"jobs\.lever\.co/([^/?#]+)",
        "ashby": r"jobs\.ashbyhq\.com/([^/?#]+)",
        "smartrecruiters": r"jobs\.smartrecruiters\.com/(?:ni/)?([^/?#]+)",
    }
    pattern = patterns.get(ats)
    if pattern:
        m = re.search(pattern, url, re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def _guess_domain(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", name.lower())
    return f"https://www.{slug}.com"


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", name.lower().replace(" ", "-"))


def _make_company(name: str, website: str = "", size_tier: str = "Startup",
                  industry: list = None) -> dict:
    return {
        "name": name,
        "career_url": "",
        "website": website,
        "ats": "custom",
        "ats_slug": "",
        "size_tier": size_tier,
        "industry": industry or ["Tech"],
        "date_added": date.today().isoformat(),
    }


def _infer_industry(description: str) -> list:
    desc_lower = description.lower()
    tags = []
    if any(w in desc_lower for w in ["ai", "machine learning", "llm", "gpt", "model"]):
        tags.append("AI")
    if any(w in desc_lower for w in ["fintech", "payment", "banking", "finance"]):
        tags.append("Fintech")
    if any(w in desc_lower for w in ["health", "medical", "biotech", "pharma"]):
        tags.append("Healthcare")
    if any(w in desc_lower for w in ["saas", "software", "platform"]):
        tags.append("SaaS")
    if any(w in desc_lower for w in ["crypto", "blockchain", "web3", "defi"]):
        tags.append("Crypto")
    return tags or ["Tech"]


if __name__ == "__main__":
    run_update()
