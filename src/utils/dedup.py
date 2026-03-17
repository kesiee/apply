"""Job deduplication utilities."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from datetime import date, timedelta
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from src.scrapers.base import Job


def find_latest_run_dir(output_dir: str, target_date: date) -> "Optional[Path]":
    """
    Return the most recent run folder for a given date.
    Handles both old (YYYY-MM-DD) and new (YYYY-MM-DD_HHMMSS) formats.
    """
    base = Path(output_dir)
    matches = sorted(base.glob(f"{target_date.isoformat()}*"))
    if matches:
        return matches[-1]
    return None


def _normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def job_key(apply_url: str, title: str = "", company: str = "") -> str:
    """
    Primary dedup key: MD5 of apply_url.
    Fallback to title|company when URL is empty.
    """
    key = apply_url.strip() if apply_url.strip() else f"{title.lower().strip()}|{company.lower().strip()}"
    return hashlib.md5(key.encode()).hexdigest()


def title_company_key(title: str, company: str) -> str:
    """
    Secondary dedup key: MD5 of normalized title+company.
    Catches the same job appearing from multiple sources (e.g. Greenhouse + Adzuna).
    """
    key = f"{_normalize(title)}|{_normalize(company)}"
    return hashlib.md5(key.encode()).hexdigest()


def load_previous_keys(output_dir: str, today: date, lookback_days: int = 3) -> set[str]:
    """
    Load job keys from the last `lookback_days` days to detect cross-day duplicates.
    Stores both URL-based and title+company keys.
    """
    keys: set[str] = set()
    base = Path(output_dir)

    for delta in range(1, lookback_days + 1):
        past_date = today - timedelta(days=delta)
        run_dirs = sorted(base.glob(f"{past_date.isoformat()}*"))
        for run_dir in run_dirs:
            raw_file = run_dir / "jobs_raw.json"
            if not raw_file.exists():
                continue
            try:
                with open(raw_file) as f:
                    jobs = json.load(f)
                for j in jobs:
                    url = j.get("apply_url", "")
                    title = j.get("title", "")
                    company = j.get("company", "")
                    keys.add(job_key(url, title, company))
                    keys.add(title_company_key(title, company))
            except (json.JSONDecodeError, KeyError):
                pass

    return keys


def dedup_jobs(jobs: list, previous_keys: set[str]) -> tuple[list, list]:
    """
    Deduplicate jobs within the current list and against previous days.
    Uses two keys per job: URL-based (primary) and title+company (secondary).
    The secondary key catches the same job appearing from multiple sources
    (e.g. company's own Greenhouse page AND Adzuna/Jooble).

    Returns:
        (unique_jobs, cross_day_flagged)
    """
    seen_url_keys: set[str] = set()
    seen_title_keys: set[str] = set()
    unique: list = []
    cross_day_flagged: list = []

    for job in jobs:
        url_k = job_key(job.apply_url, job.title, job.company)
        title_k = title_company_key(job.title, job.company)

        # Within-day dedup — skip if either key already seen
        if url_k in seen_url_keys or title_k in seen_title_keys:
            continue
        seen_url_keys.add(url_k)
        seen_title_keys.add(title_k)

        # Cross-day flag — check both keys against previous days
        if url_k in previous_keys or title_k in previous_keys:
            job.cross_day_duplicate = True
            cross_day_flagged.append(job)
        else:
            job.cross_day_duplicate = False

        unique.append(job)

    return unique, cross_day_flagged
