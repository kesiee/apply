#!/usr/bin/env python3
"""
main.py — Full pipeline:
  1. Update company list (optional, runs update_companies logic inline)
  2. Scrape jobs from all companies (last 24 hours only)
  3. Match resumes
  4. Export to dated Excel + update master_tracker
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

import yaml
from loguru import logger
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table

console = Console()


def setup_logging(cfg):
    log_path = Path(cfg.log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(sys.stderr, level=cfg.log_level, format="<green>{time:HH:mm:ss}</green> | <level>{level}</level> | {message}")
    logger.add(log_path, level="DEBUG", rotation="10 MB", retention="30 days",
               format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}")


def load_companies(companies_dir: str = "companies") -> list:
    """Load all *.yaml files from the companies/ directory. One file per company."""
    folder = Path(companies_dir)
    companies = []
    for f in sorted(folder.glob("*.yaml")):
        with open(f) as fh:
            data = yaml.safe_load(fh)
        if data and isinstance(data, dict) and data.get("name"):
            companies.append(data)
    return companies


def _scrape_one(company: dict, cfg) -> list:
    """Scrape a single company."""
    from src.scrapers import get_scraper
    scraper = get_scraper(company, cfg)
    return scraper.scrape()


def run_pipeline(skip_company_update: bool = False, scrape_delay: float = 1.0, match_workers: int = 8):
    from src.config import load_config
    from src.matchers.resume_parser import parse_all_resumes
    from src.matchers.job_matcher import match_all
    from src.exporters.excel_exporter import export_daily
    from src.utils.dedup import load_previous_keys, dedup_jobs
    from src.database import Database

    cfg = load_config()
    setup_logging(cfg)

    today = date.today()
    run_ts = datetime.now().strftime("%H%M%S")
    output_dir = Path(cfg.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    db_dir = Path(cfg.db_dir)
    db_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_dir / "jobs.db")

    console.rule(f"[bold blue]Job Pipeline — {today.isoformat()}")

    # ------------------------------------------------------------------ #
    # 1. Optionally refresh company list
    # ------------------------------------------------------------------ #
    if not skip_company_update:
        console.print("[cyan]Checking for company list updates...[/cyan]")
        try:
            from update_companies import run_update
            run_update(cfg)
        except Exception as e:
            logger.warning(f"Company update skipped: {e}")

    # ------------------------------------------------------------------ #
    # 2. Scrape jobs
    # ------------------------------------------------------------------ #
    companies = load_companies()
    console.print(f"[cyan]Scraping {len(companies)} companies for jobs in the last {cfg.hours_threshold}h...[/cyan]\n")

    all_jobs = []
    previous_keys = load_previous_keys(cfg.output_dir, today)

    # Sort by ATS platform so all companies on the same portal are scraped
    # back-to-back — avoids hammering the same API endpoint simultaneously.
    companies_sorted = sorted(companies, key=lambda c: c.get("ats", "generic"))

    console.print(
        f"[cyan]Scraping {len(companies_sorted)} companies sequentially "
        f"({scrape_delay}s between each)...[/cyan]\n"
    )

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Scraping...", total=len(companies_sorted))

        for i, company in enumerate(companies_sorted):
            ats = company.get("ats", "generic")
            progress.update(
                task,
                description=f"  [{ats:>16}] {company['name'][:28]:<28}",
            )
            try:
                jobs = _scrape_one(company, cfg)
                all_jobs.extend(jobs)
            except Exception as e:
                logger.error(f"Scraper failed for {company['name']}: {e}")
            finally:
                progress.update(task, advance=1)

            # Polite delay between companies (skip after the last one)
            if i < len(companies_sorted) - 1:
                time.sleep(scrape_delay)

    console.print(f"\n[green]Raw jobs collected: {len(all_jobs)}[/green]")

    # ------------------------------------------------------------------ #
    # 3. Deduplicate
    # ------------------------------------------------------------------ #
    unique_jobs, cross_day = dedup_jobs(all_jobs, previous_keys)
    console.print(f"After dedup: [bold]{len(unique_jobs)}[/bold] unique jobs "
                  f"([yellow]{len(cross_day)} cross-day duplicates flagged[/yellow])")

    if not unique_jobs:
        console.print("[yellow]No new jobs found. Nothing to export.[/yellow]")
        return

    # ------------------------------------------------------------------ #
    # 4. Match resumes + assign profiles
    # ------------------------------------------------------------------ #
    console.print(f"\n[cyan]Matching resumes from '{cfg.resume_folder}'...[/cyan]")
    resumes = parse_all_resumes(cfg.resume_folder)
    if resumes:
        unique_jobs = match_all(
            resumes, unique_jobs,
            override_years=cfg.my_years_experience,
            profiles=cfg.profiles if cfg.profiles else None,
            workers=match_workers,
        )
    else:
        console.print("[yellow]No resumes found — match scores will be 0[/yellow]")

    # ------------------------------------------------------------------ #
    # 5. Export to SQLite DB + Excel
    # ------------------------------------------------------------------ #
    console.print("\n[cyan]Writing to database...[/cyan]")
    new_count = db.upsert_jobs(unique_jobs)

    # Record analytics per profile
    min_score = min((p.min_match_score for p in cfg.profiles), default=cfg.min_match_score)
    if cfg.profiles:
        for profile in cfg.profiles:
            profile_jobs = [j for j in unique_jobs if j.profile == profile.name]
            if profile_jobs:
                db.record_analytics_run(today, profile.name, profile_jobs, new_count, profile.min_match_score)
    else:
        db.record_analytics_run(today, "General", unique_jobs, new_count, cfg.min_match_score)

    console.print(f"  +{new_count} new jobs added to DB")

    console.print("\n[cyan]Exporting Excel...[/cyan]")
    xlsx_path = export_daily(unique_jobs, "companies", cfg.output_dir, today, min_match_score=min_score, run_ts=run_ts)

    # ------------------------------------------------------------------ #
    # 6. Summary table
    # ------------------------------------------------------------------ #
    _print_summary(unique_jobs, cfg.min_match_score, xlsx_path)


def _print_summary(jobs, min_score: int, xlsx_path: Path):
    top = [j for j in jobs if j.match_score >= min_score]
    remote = [j for j in jobs if "Remote" in j.remote_type]

    table = Table(title="Pipeline Summary", show_header=True, header_style="bold magenta")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")

    table.add_row("Total jobs saved", str(len(jobs)))
    table.add_row(f"Top matches (score >= {min_score})", str(len(top)))
    table.add_row("Remote / hybrid jobs", str(len(remote)))

    by_size = {}
    for j in jobs:
        by_size[j.company_size_tier] = by_size.get(j.company_size_tier, 0) + 1
    for tier, cnt in sorted(by_size.items()):
        table.add_row(f"  {tier}", str(cnt))

    table.add_row("Output file", str(xlsx_path))

    console.print()
    console.print(table)
    console.print(f"\n[bold green]Done! Open the Excel file and start with the 'Top Matches' sheet.[/bold green]")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Job Application Pipeline")
    parser.add_argument("--no-update", action="store_true", help="Skip company list update")
    parser.add_argument("--scrape-delay", type=float, default=1.0,
                        help="Seconds to wait between companies (default: 1.0)")
    parser.add_argument("--match-workers", type=int, default=8,
                        help="Parallel workers for resume matching (default: 8)")
    args = parser.parse_args()
    run_pipeline(
        skip_company_update=args.no_update,
        scrape_delay=args.scrape_delay,
        match_workers=args.match_workers,
    )
