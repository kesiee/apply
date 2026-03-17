"""Parse PDF and DOCX resumes into structured Resume objects."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from loguru import logger

# ---------------------------------------------------------------------------
# Resume dataclass
# ---------------------------------------------------------------------------

@dataclass
class Resume:
    filename: str
    raw_text: str
    skills: List[str] = field(default_factory=list)
    job_titles: List[str] = field(default_factory=list)
    years_experience: Optional[int] = None
    education: List[str] = field(default_factory=list)
    keywords: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Known skills list (superset used for extraction)
# ---------------------------------------------------------------------------

_KNOWN_SKILLS = [
    "python", "go", "golang", "rust", "java", "scala", "kotlin", "c++", "c#",
    "typescript", "javascript", "sql", "postgresql", "mysql", "mongodb",
    "redis", "elasticsearch", "kafka", "spark", "flink", "airflow", "dbt",
    "terraform", "kubernetes", "docker", "aws", "gcp", "azure", "pytorch",
    "tensorflow", "jax", "triton", "cuda", "llm", "transformer", "bert",
    "gpt", "rag", "langchain", "react", "vue", "angular", "node.js",
    "fastapi", "django", "flask", "graphql", "grpc", "protobuf", "ray",
    "dask", "mlflow", "wandb", "vllm", "onnx", "machine learning",
    "deep learning", "nlp", "computer vision", "reinforcement learning",
    "data engineering", "ci/cd", "github actions", "jenkins", "datadog",
    "prometheus", "grafana", "spark", "hadoop", "hive", "bigquery",
    "redshift", "snowflake", "pandas", "numpy", "scipy", "sklearn",
    "scikit-learn", "xgboost", "lightgbm", "hugging face", "diffusion",
    "stable diffusion", "gans", "openai", "anthropic", "linux", "bash",
    "git", "rest api", "microservices", "distributed systems", "grpc",
    "rabbitmq", "celery", "nginx", "helm", "argocd", "pulumi",
]

_TITLE_PATTERNS = [
    r"software engineer",
    r"machine learning engineer",
    r"ml engineer",
    r"data engineer",
    r"data scientist",
    r"research engineer",
    r"research scientist",
    r"backend engineer",
    r"frontend engineer",
    r"full[- ]?stack engineer",
    r"platform engineer",
    r"devops engineer",
    r"site reliability engineer",
    r"sre",
    r"systems engineer",
    r"applied scientist",
    r"ai engineer",
    r"nlp engineer",
    r"computer vision engineer",
    r"infrastructure engineer",
    r"cloud engineer",
]

_EDUCATION_KEYWORDS = [
    "b.s.", "b.sc.", "bachelor", "m.s.", "m.sc.", "master", "ph.d.", "phd",
    "doctor", "associate", "computer science", "electrical engineering",
    "mathematics", "statistics", "physics", "mit", "stanford", "cmu",
    "georgia tech", "berkeley", "caltech", "harvard", "yale", "princeton",
]


def parse_resume(path: Path) -> Optional[Resume]:
    """Parse a single resume file into a Resume object."""
    suffix = path.suffix.lower()
    text = ""

    try:
        if suffix == ".pdf":
            text = _extract_pdf(path)
        elif suffix in (".docx", ".doc"):
            text = _extract_docx(path)
        else:
            logger.warning(f"Unsupported resume format: {path}")
            return None
    except Exception as e:
        logger.error(f"Failed to parse {path}: {e}")
        return None

    if not text.strip():
        logger.warning(f"Empty text extracted from {path}")
        return None

    resume = Resume(filename=path.name, raw_text=text)
    resume.skills = _extract_skills(text)
    resume.job_titles = _extract_job_titles(text)
    resume.years_experience = _estimate_years(text)
    resume.education = _extract_education(text)
    resume.keywords = _extract_keywords(text)

    return resume


def parse_resume_file(path: Path) -> Optional[Resume]:
    """Parse a single resume file. Public alias used by the ATS score tab."""
    return parse_resume(path)


def parse_all_resumes(folder: str) -> List[Resume]:
    """Parse all PDF and DOCX files in the given folder."""
    folder_path = Path(folder)
    if not folder_path.exists():
        logger.warning(f"Resume folder not found: {folder}")
        return []

    resumes = []
    for f in folder_path.iterdir():
        if f.suffix.lower() in (".pdf", ".docx", ".doc"):
            logger.info(f"Parsing resume: {f.name}")
            r = parse_resume(f)
            if r:
                resumes.append(r)

    if not resumes:
        logger.warning(f"No valid resumes found in {folder}")
    else:
        logger.info(f"Parsed {len(resumes)} resume(s)")

    return resumes


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _extract_pdf(path: Path) -> str:
    from pdfminer.high_level import extract_text
    return extract_text(str(path)) or ""


def _extract_docx(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    parts = [para.text for para in doc.paragraphs]
    # Also extract table cells
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _extract_skills(text: str) -> List[str]:
    lower = text.lower()
    found = []
    for skill in _KNOWN_SKILLS:
        if skill in lower:
            found.append(skill)
    return found


def _extract_job_titles(text: str) -> List[str]:
    lower = text.lower()
    found = []
    for pattern in _TITLE_PATTERNS:
        if re.search(pattern, lower):
            found.append(pattern.replace(r"[- ]?", " ").replace(r"[- ]", " "))
    return list(dict.fromkeys(found))  # preserve order, dedup


def _estimate_years(text: str) -> Optional[int]:
    """Estimate total years of experience from date ranges in the resume."""
    # Look for year ranges: 2019 - 2023, May 2020 – Present, etc.
    import datetime
    current_year = datetime.datetime.now().year
    _MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"

    # Match: "May 2020 – Dec 2023" or "2020 – 2023" or "2020 – Present"
    ranges = re.findall(
        rf"(?:{_MONTHS}\s+)?(20\d{{2}}|19\d{{2}})\s*[-–—]\s*(?:{_MONTHS}\s+)?(20\d{{2}}|19\d{{2}}|present|current|now)",
        text, re.IGNORECASE
    )
    total_months = 0
    for start_str, end_str in ranges:
        try:
            start = int(start_str)
            if end_str.lower() in ("present", "current", "now"):
                end = current_year
            else:
                end = int(end_str)
            if 1990 <= start <= current_year and start <= end <= current_year + 1:
                total_months += (end - start) * 12
        except ValueError:
            continue

    if total_months == 0:
        # Try "X years of experience" pattern
        m = re.search(r"(\d+)\+?\s+years?\s+of\s+(?:professional\s+)?experience", text, re.IGNORECASE)
        if m:
            return int(m.group(1))
        return None

    return max(1, total_months // 12)


def _extract_education(text: str) -> List[str]:
    lower = text.lower()
    found = []
    for kw in _EDUCATION_KEYWORDS:
        if kw in lower:
            found.append(kw)
    return found


def _extract_keywords(text: str) -> List[str]:
    """Tokenize the resume text into meaningful keywords (non-stopwords, length >= 3)."""
    _STOPWORDS = {
        "the", "and", "for", "are", "with", "that", "this", "have", "from",
        "you", "was", "not", "but", "all", "your", "they", "will", "been",
        "has", "had", "its", "can", "our", "who", "more", "also", "other",
        "into", "their", "which", "when", "there", "about", "than", "then",
        "some", "would", "these", "well", "such", "used", "using", "able",
    }
    tokens = re.findall(r"[a-z][a-z0-9+#./-]{2,}", text.lower())
    return list(dict.fromkeys(t for t in tokens if t not in _STOPWORDS))
