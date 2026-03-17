#!/usr/bin/env python3
"""
app.py — Flask web app for job management and analytics.

Usage:
    python app.py
    python app.py --port 5001
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from src.config import load_config
from src.database import Database

app = Flask(__name__)

# Lazy-loaded singletons
_cfg = None
_db = None


def get_db() -> Database:
    global _cfg, _db
    if _db is None:
        _cfg = load_config()
        db_path = Path(_cfg.db_dir) / "jobs.db"
        _db = Database(db_path)
    return _db


def _parse_json_fields(jobs: list) -> list:
    """Convert JSON-string arrays to Python lists in job dicts."""
    for j in jobs:
        for field in ("required_skills", "matched_keywords", "unmatched_keywords"):
            if isinstance(j.get(field), str):
                try:
                    j[field] = json.loads(j[field])
                except (json.JSONDecodeError, TypeError):
                    j[field] = []
    return jobs


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/jobs")
def api_jobs():
    days = int(request.args.get("days", 4))
    date_type = request.args.get("date_type", "either")
    jobs = get_db().get_recent_jobs(days=days, date_type=date_type)
    return jsonify(_parse_json_fields(jobs))


@app.route("/api/profiles")
def api_profiles():
    get_db()  # ensures _cfg is initialised
    names = [p.name for p in _cfg.profiles] if _cfg and _cfg.profiles else []
    return jsonify(names)


@app.route("/api/analytics")
def api_analytics():
    db = get_db()
    return jsonify({
        "runs": db.get_analytics_runs(),
        "profile_summary": db.get_profile_summary(),
        "score_distribution": db.get_score_distribution(),
        "top_companies": db.get_top_companies(),
    })


@app.route("/api/jobs/<job_id>/apply", methods=["POST"])
def api_toggle_applied(job_id: str):
    try:
        updated = get_db().toggle_applied(job_id)
        return jsonify(updated)
    except ValueError as e:
        return jsonify({"error": str(e)}), 404


@app.route("/api/jobs/<job_id>/status", methods=["PUT"])
def api_update_status(job_id: str):
    body = request.get_json(silent=True) or {}
    status = body.get("status", "")
    try:
        get_db().update_application_status(job_id, status)
        return jsonify({"ok": True, "status": status})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/tracker")
def api_tracker():
    jobs = get_db().get_tracker_jobs()
    return jsonify(_parse_json_fields(jobs))


@app.route("/api/analytics/applications")
def api_application_analytics():
    return jsonify(get_db().get_application_analytics())


@app.route("/api/jobs/<job_id>/notes", methods=["PUT"])
def api_update_notes(job_id: str):
    body = request.get_json(silent=True) or {}
    notes = body.get("notes", "")
    get_db().update_notes(job_id, notes)
    return jsonify({"ok": True})


@app.route("/api/jobs/<job_id>/followup", methods=["POST"])
def api_followup(job_id: str):
    body = request.get_json(silent=True) or {}
    status = body.get("status", "")
    try:
        get_db().update_followup(job_id, status)
        return jsonify({"ok": True, "status": status})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/ats-score", methods=["POST"])
def api_ats_score():
    if "resume" not in request.files:
        return jsonify({"error": "No resume file uploaded"}), 400
    job_id = request.form.get("job_id", "")
    if not job_id:
        return jsonify({"error": "job_id is required"}), 400

    f = request.files["resume"]
    ext = Path(f.filename).suffix.lower() if f.filename else ".pdf"
    if ext not in (".pdf", ".docx", ".doc"):
        return jsonify({"error": "Only PDF and DOCX files are supported"}), 400

    tmp_path = Path(tempfile.mktemp(suffix=ext))
    try:
        f.save(tmp_path)

        from src.matchers.resume_parser import parse_resume_file
        from src.matchers.job_matcher import score_resume_against_job
        from src.scrapers.base import Job

        resume = parse_resume_file(tmp_path)
        if resume is None:
            return jsonify({"error": "Could not parse resume file"}), 422

        job_row = get_db().get_job(job_id)
        if job_row is None:
            return jsonify({"error": "Job not found"}), 404

        # Build minimal Job object for scoring
        required_skills = job_row.get("required_skills", "[]")
        if isinstance(required_skills, str):
            try:
                required_skills = json.loads(required_skills)
            except Exception:
                required_skills = []

        # Allow textarea override of stored description
        description_override = request.form.get("description_override", "").strip()

        job = Job(
            title=job_row.get("job_title", ""),
            company=job_row.get("company", ""),
            company_size_tier=job_row.get("company_size", ""),
            location=job_row.get("location", ""),
            usa_based=job_row.get("usa_based", "Unknown"),
            remote_type=job_row.get("remote_type", "On-site"),
            visa_sponsorship=job_row.get("visa_sponsorship", "Not Mentioned"),
            salary_range=job_row.get("salary_range") or None,
            date_posted=None,
            apply_url=job_row.get("apply_url", ""),
            description=description_override or job_row.get("description", ""),
            ats_platform=job_row.get("ats_platform", ""),
            required_skills=required_skills,
            experience_level=job_row.get("experience_level", "Mid"),
        )

        result = score_resume_against_job(resume, job)
        return jsonify({
            "score": result.score,
            "keyword_score": result.keyword_score,
            "semantic_score": result.semantic_score,
            "title_score": result.title_score,
            "experience_score": result.experience_score,
            "matched": result.matched_keywords,
            "unmatched": result.unmatched_keywords,
            "suggestions": result.resume_suggestions,
            "job_title": job_row.get("job_title", ""),
            "company": job_row.get("company", ""),
            "apply_url": job_row.get("apply_url", ""),
            "description": (job_row.get("description", "") or "")[:2000],
        })
    finally:
        tmp_path.unlink(missing_ok=True)


@app.route("/api/ats-score-text", methods=["POST"])
def api_ats_score_text():
    """Score a resume against a manually pasted job description (no job_id needed)."""
    if "resume" not in request.files:
        return jsonify({"error": "No resume file uploaded"}), 400
    description = request.form.get("description", "").strip()
    if not description:
        return jsonify({"error": "description is required"}), 400

    f = request.files["resume"]
    ext = Path(f.filename).suffix.lower() if f.filename else ".pdf"
    if ext not in (".pdf", ".docx", ".doc"):
        return jsonify({"error": "Only PDF and DOCX files are supported"}), 400

    tmp_path = Path(tempfile.mktemp(suffix=ext))
    try:
        f.save(tmp_path)

        from src.matchers.resume_parser import parse_resume_file, _extract_skills
        from src.matchers.job_matcher import score_resume_against_job
        from src.scrapers.base import Job

        resume = parse_resume_file(tmp_path)
        if resume is None:
            return jsonify({"error": "Could not parse resume file"}), 422

        # Extract skills from the pasted description
        required_skills = _extract_skills(description)
        job_title = request.form.get("job_title", "").strip()

        job = Job(
            title=job_title,
            company="",
            company_size_tier="",
            location="",
            usa_based="Unknown",
            remote_type="On-site",
            visa_sponsorship="Not Mentioned",
            salary_range=None,
            date_posted=None,
            apply_url="",
            description=description,
            ats_platform="",
            required_skills=required_skills,
            experience_level="Mid",
        )

        result = score_resume_against_job(resume, job)
        return jsonify({
            "score": result.score,
            "keyword_score": result.keyword_score,
            "semantic_score": result.semantic_score,
            "title_score": result.title_score,
            "experience_score": result.experience_score,
            "matched": result.matched_keywords,
            "unmatched": result.unmatched_keywords,
            "suggestions": result.resume_suggestions,
            "job_title": job_title,
            "company": "",
            "apply_url": "",
        })
    finally:
        tmp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Job search web app")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--host", type=str, default="127.0.0.1")
    args = parser.parse_args()
    app.run(host=args.host, port=args.port, debug=True)
