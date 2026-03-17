#!/usr/bin/env python3
"""
export.py — Re-export a specific date's jobs to Excel (without re-scraping).

Usage:
    python export.py --date 2026-02-18
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from loguru import logger
from rich.console import Console

console = Console()


def main():
    parser = argparse.ArgumentParser(description="Re-export a specific date's jobs to Excel")
    parser.add_argument("--date", type=str, required=True, help="Date to export (YYYY-MM-DD)")
    parser.add_argument("--no-rematch", action="store_true", help="Skip resume re-matching, use stored scores")
    args = parser.parse_args()

    target_date = date.fromisoformat(args.date)

    from src.config import load_config
    from src.scrapers.base import Job
    from src.matchers.resume_parser import parse_all_resumes
    from src.matchers.job_matcher import match_all
    from src.exporters.excel_exporter import export_daily
    from src.database import Database
    from src.utils.dedup import find_latest_run_dir

    cfg = load_config()

    logger.remove()
    logger.add(sys.stderr, level=cfg.log_level,
               format="<green>{time:HH:mm:ss}</green> | <level>{level}</level> | {message}")

    dated_dir = find_latest_run_dir(cfg.output_dir, target_date)
    if dated_dir is None:
        console.print(f"[red]No run folder found for {target_date} in {cfg.output_dir}[/red]")
        sys.exit(1)
    raw_json = dated_dir / "jobs_raw.json"

    if not raw_json.exists():
        console.print(f"[red]No raw jobs file found in {dated_dir}[/red]")
        sys.exit(1)

    console.print(f"[cyan]Loading {raw_json}...[/cyan]")
    with open(raw_json) as f:
        raw_list = json.load(f)

    jobs = []
    for d in raw_list:
        date_posted = None
        if d.get("date_posted"):
            try:
                date_posted = datetime.fromisoformat(d["date_posted"])
            except ValueError:
                pass

        skills = [s.strip() for s in d.get("required_skills", "").split(",") if s.strip()]

        j = Job(
            title=d.get("title", ""),
            company=d.get("company", ""),
            company_size_tier=d.get("company_size_tier", ""),
            location=d.get("location", ""),
            usa_based=d.get("usa_based", "Unknown"),
            remote_type=d.get("remote_type", "On-site"),
            visa_sponsorship=d.get("visa_sponsorship", "Not Mentioned"),
            salary_range=d.get("salary_range") or None,
            date_posted=date_posted,
            apply_url=d.get("apply_url", ""),
            description=d.get("description", ""),
            ats_platform=d.get("ats_platform", ""),
            required_skills=skills,
            experience_level=d.get("experience_level", "Mid"),
            cross_day_duplicate=d.get("cross_day_duplicate", False),
            city=d.get("city", ""),
            state=d.get("state", ""),
            best_resume=d.get("best_resume", ""),
            match_score=d.get("match_score", 0.0),
            job_id=d.get("job_id", ""),
            profile=d.get("profile", ""),
        )
        jobs.append(j)

    console.print(f"Loaded [bold]{len(jobs)}[/bold] jobs.")

    if not args.no_rematch:
        console.print("[cyan]Re-matching resumes...[/cyan]")
        resumes = parse_all_resumes(cfg.resume_folder)
        if resumes:
            jobs = match_all(
                resumes, jobs,
                override_years=cfg.my_years_experience,
                profiles=cfg.profiles if cfg.profiles else None,
            )
        else:
            console.print("[yellow]No resumes found — using stored match scores.[/yellow]")

    min_score = min((p.min_match_score for p in cfg.profiles), default=cfg.min_match_score)
    xlsx_path = export_daily(jobs, "companies", cfg.output_dir, target_date, min_match_score=min_score)

    db_dir = Path(cfg.db_dir)
    db_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_dir / "jobs.db")
    db.upsert_jobs(jobs)

    console.print(f"\n[bold green]Exported: {xlsx_path}[/bold green]")


if __name__ == "__main__":
    main()
