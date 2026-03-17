"""SQLite database manager for job storage and analytics."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from src.scrapers.base import Job

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    job_title TEXT,
    company TEXT,
    company_size TEXT,
    location TEXT,
    city TEXT,
    state TEXT,
    usa_based TEXT,
    remote_type TEXT,
    visa_sponsorship TEXT,
    salary_range TEXT,
    job_date_pub TEXT,
    date_scraped TEXT,
    apply_url TEXT,
    ats_platform TEXT,
    required_skills TEXT,
    experience_level TEXT,
    profile TEXT,
    match_score REAL DEFAULT 0,
    best_resume TEXT,
    matched_keywords TEXT,
    unmatched_keywords TEXT,
    resume_suggestions TEXT,
    cross_day_duplicate INTEGER DEFAULT 0,
    description TEXT DEFAULT '',
    applied INTEGER DEFAULT 0,
    applied_date TEXT DEFAULT NULL,
    application_status TEXT DEFAULT NULL,
    status_updated_at TEXT DEFAULT NULL,
    notes TEXT DEFAULT '',
    follow_up_status TEXT DEFAULT NULL,
    follow_up_date TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS analytics_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT,
    profile TEXT,
    total_jobs INTEGER,
    new_jobs_added INTEGER,
    avg_score REAL,
    min_score REAL,
    max_score REAL,
    jobs_above_threshold INTEGER,
    remote_jobs INTEGER
);
"""

# Columns to add to existing DBs (migration — silently skipped if already present)
_MIGRATIONS = [
    "ALTER TABLE jobs ADD COLUMN description TEXT DEFAULT ''",
    "ALTER TABLE jobs ADD COLUMN applied INTEGER DEFAULT 0",
    "ALTER TABLE jobs ADD COLUMN applied_date TEXT DEFAULT NULL",
    "ALTER TABLE jobs ADD COLUMN application_status TEXT DEFAULT NULL",
    "ALTER TABLE jobs ADD COLUMN status_updated_at TEXT DEFAULT NULL",
    "ALTER TABLE jobs ADD COLUMN notes TEXT DEFAULT ''",
    "ALTER TABLE jobs ADD COLUMN follow_up_status TEXT DEFAULT NULL",
    "ALTER TABLE jobs ADD COLUMN follow_up_date TEXT DEFAULT NULL",
]

_VALID_STATUSES = {"submitted", "in_review", "interviewing", "offer_extended", "rejected", "ghosted"}

# Columns that belong to the scraper/matcher — safe to update on every upsert
_SCRAPE_COLS = [
    "job_title", "company", "company_size", "location", "city", "state",
    "usa_based", "remote_type", "visa_sponsorship", "salary_range",
    "job_date_pub", "date_scraped", "apply_url", "ats_platform",
    "required_skills", "experience_level", "profile", "match_score",
    "best_resume", "matched_keywords", "unmatched_keywords",
    "resume_suggestions", "cross_day_duplicate", "description",
]


class Database:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        with self._conn() as conn:
            conn.executescript(_SCHEMA)
            # Migration: add new columns to existing DBs
            for sql in _MIGRATIONS:
                try:
                    conn.execute(sql)
                except sqlite3.OperationalError:
                    pass  # column already exists

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def upsert_jobs(self, jobs: "List[Job]") -> int:
        """
        Insert new jobs or update scraping/match columns for existing ones.
        Never overwrites tracker columns (applied, applied_date, application_status, status_updated_at).
        Returns number of newly inserted rows.
        """
        if not jobs:
            return 0

        with self._conn() as conn:
            existing = {
                row[0]
                for row in conn.execute(
                    f"SELECT job_id FROM jobs WHERE job_id IN ({','.join('?' * len(jobs))})",
                    [j.job_id for j in jobs],
                )
            }

            new_count = 0
            for j in jobs:
                vals = (
                    j.title,
                    j.company,
                    j.company_size_tier,
                    j.location,
                    j.city,
                    j.state,
                    j.usa_based,
                    j.remote_type,
                    j.visa_sponsorship,
                    j.salary_range or "",
                    j.date_posted.isoformat() if j.date_posted else "",
                    j.date_scraped.isoformat() if j.date_scraped else "",
                    j.apply_url,
                    j.ats_platform,
                    json.dumps(j.required_skills),
                    j.experience_level,
                    j.profile,
                    j.match_score,
                    j.best_resume,
                    json.dumps(j.matched_keywords),
                    json.dumps(j.unmatched_keywords),
                    j.resume_suggestions,
                    1 if j.cross_day_duplicate else 0,
                    j.description,
                )

                if j.job_id not in existing:
                    # New job — full insert with tracker cols at defaults
                    conn.execute(
                        f"""
                        INSERT INTO jobs (job_id, {', '.join(_SCRAPE_COLS)})
                        VALUES (?, {', '.join('?' * len(_SCRAPE_COLS))})
                        """,
                        (j.job_id, *vals),
                    )
                    new_count += 1
                else:
                    # Existing job — update scraping/match cols only
                    set_clause = ", ".join(f"{c} = ?" for c in _SCRAPE_COLS)
                    conn.execute(
                        f"UPDATE jobs SET {set_clause} WHERE job_id = ?",
                        (*vals, j.job_id),
                    )

        logger.info(f"DB upsert: {len(jobs)} jobs processed, {new_count} new")
        return new_count

    def toggle_applied(self, job_id: str) -> dict:
        """Toggle applied status. Returns the updated job row."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            row = conn.execute("SELECT applied FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                raise ValueError(f"Job {job_id} not found")

            if row["applied"] == 0:
                conn.execute(
                    """UPDATE jobs SET applied=1, applied_date=?, application_status='submitted',
                       status_updated_at=? WHERE job_id=?""",
                    (now, now, job_id),
                )
            else:
                conn.execute(
                    """UPDATE jobs SET applied=0, applied_date=NULL, application_status=NULL,
                       status_updated_at=NULL WHERE job_id=?""",
                    (job_id,),
                )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(updated)

    def update_application_status(self, job_id: str, status: str) -> None:
        """Manually update application status."""
        if status not in _VALID_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET application_status=?, status_updated_at=? WHERE job_id=?",
                (status, now, job_id),
            )

    def update_notes(self, job_id: str, notes: str) -> None:
        """Save free-text notes for an application."""
        with self._conn() as conn:
            conn.execute("UPDATE jobs SET notes=? WHERE job_id=?", (notes.strip(), job_id))

    def update_followup(self, job_id: str, status: str) -> None:
        """Record follow-up outcome. status: 'done' | 'not_reachable' | 'reset'."""
        if status not in ("done", "not_reachable", "reset"):
            raise ValueError(f"Invalid follow-up status: {status}")
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            if status == "reset":
                conn.execute(
                    "UPDATE jobs SET follow_up_status=NULL, follow_up_date=NULL WHERE job_id=?",
                    (job_id,),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET follow_up_status=?, follow_up_date=? WHERE job_id=?",
                    (status, now, job_id),
                )

    def record_analytics_run(
        self,
        run_date: date,
        profile: str,
        jobs: "List[Job]",
        new_jobs_added: int,
        threshold: int,
    ) -> None:
        """Append one analytics_runs row per profile per pipeline run."""
        if not jobs:
            return
        scores = [j.match_score for j in jobs]
        remote = sum(1 for j in jobs if "remote" in j.remote_type.lower())

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO analytics_runs
                    (run_date, profile, total_jobs, new_jobs_added,
                     avg_score, min_score, max_score, jobs_above_threshold, remote_jobs)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_date.isoformat(),
                    profile,
                    len(jobs),
                    new_jobs_added,
                    round(sum(scores) / len(scores), 1),
                    round(min(scores), 1),
                    round(max(scores), 1),
                    sum(1 for s in scores if s >= threshold),
                    remote,
                ),
            )

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def get_recent_jobs(self, days: int = 4, date_type: str = "either") -> List[dict]:
        """
        Return jobs within the given window.
        date_type: 'published' → filter by job_date_pub only
                   'scraped'   → filter by date_scraped only
                   'either'    → job_date_pub OR (if empty) date_scraped
        """
        from datetime import timedelta
        ago = (datetime.utcnow() - timedelta(days=days)).isoformat()

        if date_type == "published":
            where = "job_date_pub != '' AND job_date_pub >= ?"
            params = (ago,)
        elif date_type == "scraped":
            where = "date_scraped >= ?"
            params = (ago,)
        else:  # either
            where = "(job_date_pub != '' AND job_date_pub >= ?) OR (job_date_pub = '' AND date_scraped >= ?)"
            params = (ago, ago)

        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE {where} ORDER BY match_score DESC", params
            ).fetchall()
        return [dict(r) for r in rows]

    def get_job(self, job_id: str) -> Optional[dict]:
        """Fetch a single job by job_id."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def get_tracker_jobs(self) -> List[dict]:
        """
        Return all applied jobs. Auto-ghosts submissions/in_review older than 30 days.
        Adds computed field follow_up_due=True when follow-up is overdue (>5 days, not yet actioned).
        """
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        ghost_cutoff = (now_dt - timedelta(days=30)).isoformat()
        followup_cutoff = (now_dt - timedelta(days=5)).isoformat()

        with self._conn() as conn:
            # Auto-ghost stale applications
            conn.execute(
                """
                UPDATE jobs SET application_status='ghosted', status_updated_at=?
                WHERE applied=1
                  AND application_status IN ('submitted', 'in_review')
                  AND applied_date IS NOT NULL
                  AND applied_date <= ?
                """,
                (now, ghost_cutoff),
            )
            rows = conn.execute(
                "SELECT * FROM jobs WHERE applied=1 ORDER BY applied_date DESC"
            ).fetchall()

        jobs = []
        for r in rows:
            d = dict(r)
            # follow_up_due: applied >5 days ago, status submitted/in_review, no follow-up yet
            applied_date = d.get("applied_date") or ""
            d["follow_up_due"] = bool(
                applied_date
                and applied_date <= followup_cutoff
                and d.get("application_status") in ("submitted", "in_review")
                and not d.get("follow_up_status")
            )
            jobs.append(d)
        return jobs

    def get_all_jobs(self) -> List[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY match_score DESC").fetchall()
        return [dict(r) for r in rows]

    def get_analytics_runs(self) -> List[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM analytics_runs ORDER BY run_id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_profile_summary(self) -> List[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT profile,
                       COUNT(*) as total,
                       ROUND(AVG(match_score), 1) as avg_score,
                       ROUND(MAX(match_score), 1) as max_score
                FROM jobs
                GROUP BY profile
                ORDER BY avg_score DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def get_score_distribution(self) -> List[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT
                    CAST(match_score / 10 AS INTEGER) * 10 AS bucket,
                    COUNT(*) AS count
                FROM jobs
                GROUP BY bucket
                ORDER BY bucket ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def get_top_companies(self, limit: int = 15) -> List[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT company, COUNT(*) as job_count,
                       ROUND(AVG(match_score), 1) as avg_score
                FROM jobs
                GROUP BY company
                ORDER BY job_count DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_application_analytics(self) -> dict:
        """Application-specific analytics for the tracker stats section."""
        with self._conn() as conn:
            # Basic counts
            total_applied = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE applied=1"
            ).fetchone()[0]

            first_applied = conn.execute(
                "SELECT MIN(applied_date) FROM jobs WHERE applied=1 AND applied_date IS NOT NULL"
            ).fetchone()[0]

            last_applied = conn.execute(
                "SELECT MAX(applied_date) FROM jobs WHERE applied=1 AND applied_date IS NOT NULL"
            ).fetchone()[0]

            # Days since first pipeline run (proxy for "jobless days")
            first_run = conn.execute(
                "SELECT MIN(run_date) FROM analytics_runs"
            ).fetchone()[0]

            days_since_start = None
            if first_run:
                try:
                    start = date.fromisoformat(first_run[:10])
                    days_since_start = (date.today() - start).days
                except ValueError:
                    pass

            # By status breakdown
            status_rows = conn.execute(
                """
                SELECT application_status, COUNT(*) as cnt
                FROM jobs WHERE applied=1
                GROUP BY application_status
                """
            ).fetchall()
            by_status = {r["application_status"] or "submitted": r["cnt"] for r in status_rows}

            # Weekly timeline: week string + status + count
            timeline_rows = conn.execute(
                """
                SELECT
                    strftime('%Y-W%W', applied_date) AS week,
                    application_status,
                    COUNT(*) AS cnt
                FROM jobs
                WHERE applied=1 AND applied_date IS NOT NULL
                GROUP BY week, application_status
                ORDER BY week ASC
                """
            ).fetchall()
            weekly_timeline = [dict(r) for r in timeline_rows]

        return {
            "total_applied": total_applied,
            "first_applied": first_applied[:10] if first_applied else None,
            "last_applied": last_applied[:10] if last_applied else None,
            "days_since_start": days_since_start,
            "by_status": by_status,
            "weekly_timeline": weekly_timeline,
        }
