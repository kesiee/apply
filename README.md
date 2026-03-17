# Job Application Automation System

An automated pipeline that scrapes job postings from 175+ company career pages and job board APIs, scores them against your resumes using TF-IDF + sentence-transformer matching, and serves results through a Flask web dashboard.

## Features

- **Multi-source scraping** — Greenhouse, Lever, Ashby, Workday, SmartRecruiters, plus generic BS4/Playwright fallback
- **Job board APIs** — Adzuna and Jooble integration for broader coverage
- **Resume matching** — TF-IDF + sentence-transformers scoring with per-profile thresholds
- **Multi-profile support** — ML Engineer, Data Scientist, Data Engineer (configurable)
- **Smart dedup** — URL-based + title/company cross-source deduplication across 3-day windows
- **Location filtering** — USA-only, remote, state-level filters with auto-parsing
- **SQLite storage** — Full job history with application tracking (status, notes, follow-ups)
- **Excel export** — 7-sheet dated workbook per run
- **Web dashboard** — 4-tab Flask UI with filtering, sorting, ATS scoring, and analytics
- **Cron scheduling** — Weekday multi-run schedule with boot-time catch-up

## Quick Start

### 1. Clone and set up

```bash
git clone https://github.com/kesiee/apply.git
cd apply
./setup.sh
```

This creates a `apply` conda environment (Python 3.11), installs dependencies, and sets up Playwright.

### 2. Configure

```bash
cp config.yaml.example config.yaml
```

Edit `config.yaml` to set:
- Your target job titles and profiles
- Target locations
- Years of experience
- API keys for Adzuna and/or Jooble (optional, free tiers available)
- Filtering thresholds

### 3. Add resumes

Drop your PDF/DOCX resume files into the `resumes/` folder. The matcher will score jobs against all resumes and pick the best match per job.

### 4. Run the pipeline

```bash
conda activate apply

# Full run (update company list + scrape + match + export)
python main.py

# Scrape only (skip company list update)
python main.py --no-update
```

### 5. View results

```bash
./run_app.sh
# Open http://127.0.0.1:5000
```

## Architecture

```
scrape  -->  dedup  -->  match resumes  -->  assign profiles
                |
                +--> SQLite (db/jobs.db)
                +--> JSON   (output/YYYY-MM-DD_HHMMSS/jobs_raw.json)
                +--> Excel  (output/YYYY-MM-DD_HHMMSS/job_applications_*.xlsx)
```

### Project Structure

```
apply/
├── main.py                  # Full pipeline runner
├── app.py                   # Flask web app (4 tabs)
├── update_companies.py      # Discover new companies from job boards
├── match_resumes.py         # Re-run matching on existing raw JSON
├── export.py                # Re-export specific date to Excel
├── config.yaml.example      # Configuration template
├── requirements.txt         # Python dependencies
├── setup.sh                 # One-time environment setup
├── run_pipeline.sh          # Pipeline runner (for cron)
├── run_app.sh               # Web app launcher
├── run_catchup.sh           # Boot-time catch-up script
├── schedule_cron.sh         # Cron job installer
├── companies/               # 175+ company YAML configs
├── resumes/                 # Your resume files (PDF/DOCX)
├── templates/
│   └── index.html           # Bootstrap 5 + Chart.js frontend
└── src/
    ├── config.py            # Config + Profile dataclasses
    ├── database.py          # SQLite manager (jobs + analytics)
    ├── scrapers/
    │   ├── base.py          # Job dataclass, BaseScraper ABC
    │   ├── generic.py       # Generic BS4/Playwright scraper
    │   ├── greenhouse.py    # Greenhouse ATS scraper
    │   ├── lever.py         # Lever ATS scraper
    │   ├── ashby.py         # Ashby ATS scraper
    │   ├── workday.py       # Workday ATS scraper
    │   ├── smartrecruiters.py
    │   ├── adzuna.py        # Adzuna API scraper
    │   └── jooble.py        # Jooble API scraper
    ├── matchers/
    │   ├── job_matcher.py   # TF-IDF + semantic scorer
    │   └── resume_parser.py # PDF/DOCX resume parser
    ├── exporters/
    │   └── excel_exporter.py # 7-sheet Excel builder
    └── utils/
        ├── dedup.py         # URL + title/company dedup
        ├── location_parser.py
        └── rate_limiter.py
```

## Web Dashboard

The Flask app serves four tabs at `http://127.0.0.1:5000`:

### Jobs
Browse scraped jobs with filters (days, profile, remote, visa, min score, search). Multi-column sortable.

![Jobs Tab](app_images/apply_jobboard.png)

### Tracker
Track application status (submitted, interviewing, offer, rejected, ghosted). Auto-ghosts after 30 days.

![Tracker Tab](app_images/apply_tracker.png)

### ATS Score
Score a resume against any job description — either from the database or pasted text.

![ATS Score Tab](app_images/apply_ats_score.png)

### Analytics
Scraping stats + application analytics with pie charts and stacked timelines.

![Analytics — Overview](app_images/apply_analyitcs_1.png)
![Analytics — Application Stats](app_images/apply_analyitcs_2.png)
![Analytics — Timeline](app_images/apply_analyitcs_3.png)
![Analytics — Breakdown](app_images/apply_analyitcs_4.png)

## Cron Scheduling

Use `schedule_cron.sh` for basic setup, or configure manually:

```cron
# Weekdays: full run at 9 AM, scrape-only at 12/3/6 PM
0 9        * * 1-5  /path/to/run_pipeline.sh
0 12,15,18 * * 1-5  /path/to/run_pipeline.sh --no-update

# Weekends: full run at 6 PM
0 18       * * 6,0  /path/to/run_pipeline.sh

# Boot catch-up (runs if today's pipeline was missed)
@reboot sleep 90 && /path/to/run_catchup.sh
```

## Adding Companies

Each company is a YAML file in `companies/`:

```yaml
name: Company Name
careers_url: https://company.com/careers
ats: greenhouse          # greenhouse, lever, ashby, workday, smartrecruiters, or generic
greenhouse_slug: company # ATS-specific identifier
```

Run `python update_companies.py` to auto-discover new companies from Adzuna/Jooble results.

## CLI Options

```
python main.py [OPTIONS]

  --no-update          Skip company list update
  --scrape-delay N     Seconds between scrapes (default: 1.0)
  --companies DIR      Company YAML directory (default: companies)
```

## Requirements

- Python 3.11+
- Conda (Miniconda or Miniforge)
- Playwright Chromium (installed by `setup.sh`)

## License

MIT
