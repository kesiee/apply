"""Scraper factory — picks the right scraper for a company's ATS."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.scrapers.base import BaseScraper
    from src.config import Config


def get_scraper(company: dict, config: "Config") -> "BaseScraper":
    ats = company.get("ats", "custom").lower()

    if ats == "greenhouse":
        from src.scrapers.greenhouse import GreenhouseScraper
        return GreenhouseScraper(company, config)
    elif ats == "lever":
        from src.scrapers.lever import LeverScraper
        return LeverScraper(company, config)
    elif ats == "ashby":
        from src.scrapers.ashby import AshbyScraper
        return AshbyScraper(company, config)
    elif ats == "workday":
        from src.scrapers.workday import WorkdayScraper
        return WorkdayScraper(company, config)
    elif ats == "smartrecruiters":
        from src.scrapers.smartrecruiters import SmartRecruitersScraper
        return SmartRecruitersScraper(company, config)
    elif ats == "adzuna":
        from src.scrapers.adzuna import AdzunaScraper
        return AdzunaScraper(company, config)
    elif ats == "jooble":
        from src.scrapers.jooble import JoobleScraper
        return JoobleScraper(company, config)
    else:
        from src.scrapers.generic import GenericScraper
        return GenericScraper(company, config)
