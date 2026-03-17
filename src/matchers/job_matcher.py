"""Score resumes against job descriptions and pick the best match."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List, Tuple, Optional, TYPE_CHECKING

import numpy as np
from loguru import logger
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

if TYPE_CHECKING:
    from src.scrapers.base import Job
    from src.matchers.resume_parser import Resume

# Lazy-loaded sentence transformer
_st_model = None


def _get_st_model():
    global _st_model
    if _st_model is None:
        try:
            from sentence_transformers import SentenceTransformer
            logger.info("Loading sentence transformer model (all-MiniLM-L6-v2)...")
            _st_model = SentenceTransformer("all-MiniLM-L6-v2")
            logger.info("Sentence transformer loaded.")
        except Exception as e:
            logger.warning(f"Could not load sentence transformer: {e}. Falling back to TF-IDF only.")
            _st_model = "unavailable"
    return _st_model if _st_model != "unavailable" else None


# Experience level ordering for alignment scoring
_LEVEL_ORDER = {
    "Entry": 0,
    "Mid": 1,
    "Senior": 2,
    "Staff": 3,
    "Principal": 4,
    "Director+": 5,
}


@dataclass
class MatchResult:
    resume_filename: str
    job_title: str
    company: str
    score: float                    # Overall 0–100
    keyword_score: float            # TF-IDF based
    semantic_score: float           # Sentence transformer based (0 if unavailable)
    title_score: float              # Job title overlap
    experience_score: float         # Experience level alignment
    skill_overlap: List[str]        # Matched skills
    matched_keywords: List[str] = field(default_factory=list)
    unmatched_keywords: List[str] = field(default_factory=list)
    resume_suggestions: str = ""


def score_resume_against_job(resume: "Resume", job: "Job") -> MatchResult:
    """
    Compute a 0–100 match score between a resume and a job posting.

    Component weights:
        keyword_score    : 30% (TF-IDF cosine similarity on text corpora)
        semantic_score   : 30% (Sentence transformer cosine similarity)
        title_score      : 20% (how well resume job titles match job title)
        experience_score : 20% (experience level alignment)
    """
    # ---- Keyword / TF-IDF ----
    try:
        keyword_score = _tfidf_similarity(resume.raw_text, job.description + " " + job.title)
    except Exception:
        keyword_score = 0.0

    # ---- Semantic similarity ----
    semantic_score = 0.0
    model = _get_st_model()
    if model is not None:
        try:
            # Use more text for better representation
            resume_emb = model.encode(resume.raw_text[:4000], normalize_embeddings=True)
            job_emb = model.encode(
                (job.title + " " + job.description)[:4000],
                normalize_embeddings=True,
            )
            semantic_score = float(np.dot(resume_emb, job_emb))
            semantic_score = max(0.0, min(1.0, semantic_score))
        except Exception as e:
            logger.debug(f"Semantic scoring failed: {e}")

    # ---- Title score ----
    title_score = _title_similarity(resume.job_titles, job.title)

    # ---- Experience alignment ----
    experience_score = _experience_alignment(resume.years_experience, job.experience_level)

    # ---- Skill overlap ----
    job_skills_lower = {s.lower() for s in job.required_skills}
    resume_skills_lower = {s.lower() for s in resume.skills}
    skill_overlap = sorted(job_skills_lower & resume_skills_lower)
    unmatched = sorted(job_skills_lower - resume_skills_lower)
    suggestions = (
        f"Consider adding to resume: {', '.join(unmatched[:6])}"
        if unmatched else ""
    )

    # Boost keyword score if strong skill overlap
    if job_skills_lower:
        skill_ratio = len(skill_overlap) / len(job_skills_lower)
        keyword_score = min(1.0, keyword_score + skill_ratio * 0.2)

    # Calibrate: raw cosine similarities top out at 0.3–0.5 for related docs,
    # so scale them up to use the full 0–1 range before weighting.
    keyword_scaled = min(1.0, keyword_score * 2.5)
    semantic_scaled = min(1.0, semantic_score * 1.5)

    # ---- Weighted aggregate ----
    if model is not None:
        # With semantic model
        raw = (
            keyword_scaled * 0.30
            + semantic_scaled * 0.30
            + title_score * 0.20
            + experience_score * 0.20
        )
    else:
        # Without semantic model — reweight
        raw = (
            keyword_scaled * 0.50
            + title_score * 0.30
            + experience_score * 0.20
        )

    overall = round(raw * 100, 1)

    return MatchResult(
        resume_filename=resume.filename,
        job_title=job.title,
        company=job.company,
        score=overall,
        keyword_score=round(keyword_score * 100, 1),
        semantic_score=round(semantic_score * 100, 1),
        title_score=round(title_score * 100, 1),
        experience_score=round(experience_score * 100, 1),
        skill_overlap=skill_overlap,
        matched_keywords=skill_overlap,
        unmatched_keywords=unmatched,
        resume_suggestions=suggestions,
    )


def best_match_for_job(resumes: List["Resume"], job: "Job") -> Tuple[Optional["Resume"], MatchResult | None]:
    """Return the (resume, MatchResult) with the highest score for a job."""
    if not resumes:
        return None, None

    best_resume = None
    best_result = None

    for resume in resumes:
        result = score_resume_against_job(resume, job)
        if best_result is None or result.score > best_result.score:
            best_result = result
            best_resume = resume

    return best_resume, best_result


def _match_one(resumes: List["Resume"], job: "Job", profiles: Optional[list]) -> "Job":
    """Score one job against all resumes and assign profile. Safe to run in a thread."""
    _, result = best_match_for_job(resumes, job)
    if result:
        job.best_resume = result.resume_filename
        job.match_score = result.score
        job.matched_keywords = result.matched_keywords
        job.unmatched_keywords = result.unmatched_keywords
        job.resume_suggestions = result.resume_suggestions

    if profiles:
        for profile in profiles:
            if profile.matches_title(job.title):
                job.profile = profile.name
                break
        else:
            job.profile = "General"
    elif not job.profile:
        job.profile = "General"

    return job


def match_all(resumes: List["Resume"], jobs: List["Job"],
              override_years: Optional[int] = None,
              profiles: Optional[list] = None,
              workers: int = 8) -> List["Job"]:
    """
    For each job, find the best-matching resume and annotate the job in-place.
    override_years: if set (from config.my_years_experience), replaces the
                    resume-parsed years_experience for all resumes.
    profiles: list of Profile objects for profile assignment.
    workers: parallel threads for scoring (torch/numpy release the GIL).
    """
    if not resumes:
        logger.warning("No resumes found — skipping matching, all scores will be 0")
        return jobs

    # Apply override if configured
    if override_years is not None:
        for r in resumes:
            r.years_experience = override_years
        logger.info(f"Using configured years_experience={override_years} for all resumes")

    logger.info(f"Matching {len(resumes)} resume(s) against {len(jobs)} job(s) "
                f"using {workers} workers...")

    # Pre-load sentence transformer once before threading to avoid race on lazy init
    _get_st_model()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_match_one, resumes, job, profiles): job for job in jobs}
        for future in as_completed(futures):
            try:
                future.result()  # job mutated in-place; exceptions surface here
            except Exception as e:
                logger.error(f"Match error for job: {e}")

    logger.info("Matching complete.")
    return jobs


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _tfidf_similarity(text_a: str, text_b: str) -> float:
    if not text_a or not text_b:
        return 0.0
    try:
        vec = TfidfVectorizer(max_features=5000, stop_words="english", ngram_range=(1, 2))
        tfidf = vec.fit_transform([text_a[:8000], text_b[:8000]])
        sim = cosine_similarity(tfidf[0:1], tfidf[1:2])[0][0]
        return float(sim)
    except Exception:
        return 0.0


def _title_similarity(resume_titles: List[str], job_title: str) -> float:
    if not resume_titles or not job_title:
        return 0.0

    job_words = set(re.findall(r"\w+", job_title.lower()))
    best = 0.0

    for rt in resume_titles:
        resume_words = set(re.findall(r"\w+", rt.lower()))
        if not resume_words or not job_words:
            continue
        overlap = len(resume_words & job_words)
        union = len(resume_words | job_words)
        score = overlap / union if union else 0.0
        best = max(best, score)

    return best


def _experience_alignment(resume_years: Optional[int], job_level: str) -> float:
    """
    Return a 0–1 score based on how well the candidate's experience aligns
    with the job's required level.
    """
    level_to_min_years = {
        "Entry": 0,
        "Mid": 2,
        "Senior": 5,
        "Staff": 8,
        "Principal": 10,
        "Director+": 12,
    }

    if resume_years is None:
        return 0.5  # neutral when we can't determine

    target_min = level_to_min_years.get(job_level, 2)

    if resume_years >= target_min:
        # Check for over-qualification
        over = resume_years - target_min
        if over > 10:
            return 0.6   # heavily over-qualified
        elif over > 5:
            return 0.8
        return 1.0
    else:
        gap = target_min - resume_years
        if gap > 5:
            return 0.1
        elif gap > 3:
            return 0.3
        elif gap > 1:
            return 0.6
        return 0.8
