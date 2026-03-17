"""Excel exporter — creates the dated workbook and updates master_tracker.xlsx."""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, TYPE_CHECKING

import pandas as pd
from loguru import logger
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

if TYPE_CHECKING:
    from src.scrapers.base import Job


# ---------------------------------------------------------------------------
# Column definitions
# ---------------------------------------------------------------------------

_ALL_JOBS_COLS = [
    "job_title", "Company", "Profile", "Company Size", "Location", "City", "State",
    "USA Based", "Remote Type", "Visa Sponsorship",
    "Salary Range", "job_date_pub", "Apply URL",
    "ATS Platform", "Required Skills", "Experience Level",
    "Best Resume", "Match Score", "Matched Keywords", "Unmatched Keywords",
    "Resume Suggestions", "Cross-Day Duplicate",
]

_TRACKER_COLS = [
    "job_title", "Company", "Profile", "Location", "Remote Type", "Apply URL",
    "Match Score", "Best Resume", "Resume Suggestions",
]

_LOCATION_SUMMARY_COLS = ["Region", "Count", "Pct of Total"]

# Style constants
_HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
_TOP_FILL   = PatternFill("solid", fgColor="E2EFDA")
_ALT_FILL   = PatternFill("solid", fgColor="F2F2F2")
_LINK_FONT  = Font(color="0563C1", underline="single")
_THIN = Side(style="thin", color="D9D9D9")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def export_daily(
    jobs: List["Job"],
    companies_yaml_path: str,
    output_dir: str,
    run_date: date,
    min_match_score: int = 50,
    run_ts: Optional[str] = None,
) -> Path:
    """Create the dated+timestamped output folder and Excel workbook. Returns the xlsx path."""
    ts = run_ts or datetime.now().strftime("%H%M%S")
    folder_name = f"{run_date.isoformat()}_{ts}"
    dated_dir = Path(output_dir) / folder_name
    dated_dir.mkdir(parents=True, exist_ok=True)

    # Persist raw JSON alongside Excel for cross-day dedup
    raw_json_path = dated_dir / "jobs_raw.json"
    with open(raw_json_path, "w") as f:
        json.dump([j.to_dict() for j in jobs], f, indent=2)

    xlsx_path = dated_dir / f"job_applications_{folder_name}.xlsx"
    _write_workbook(jobs, companies_yaml_path, xlsx_path, run_date, min_match_score)
    logger.info(f"Excel written: {xlsx_path}")
    return xlsx_path


def update_master_tracker(xlsx_path: Path, master_path: Path) -> None:
    """
    Read today's Application Tracker sheet and append any new rows to master_tracker.xlsx.
    Creates master_tracker if it doesn't exist yet.
    """
    # Read today's jobs as a seed for the tracker
    try:
        today_df = pd.read_excel(xlsx_path, sheet_name="Application Tracker")
    except Exception as e:
        logger.error(f"Could not read Application Tracker from {xlsx_path}: {e}")
        return

    if not master_path.exists():
        logger.info(f"Creating master tracker at {master_path}")
        with pd.ExcelWriter(master_path, engine="openpyxl") as writer:
            today_df.to_excel(writer, sheet_name="All Applications", index=False)
        _style_master(master_path)
        return

    # Append new rows (deduplicate by Apply URL)
    try:
        master_df = pd.read_excel(master_path, sheet_name="All Applications")
    except Exception:
        master_df = pd.DataFrame(columns=today_df.columns)

    existing_urls = set(master_df["Apply URL"].dropna().astype(str))
    new_rows = today_df[~today_df["Apply URL"].astype(str).isin(existing_urls)]

    if new_rows.empty:
        logger.info("No new rows to append to master tracker")
        return

    combined = pd.concat([master_df, new_rows], ignore_index=True)

    with pd.ExcelWriter(master_path, engine="openpyxl") as writer:
        combined.to_excel(writer, sheet_name="All Applications", index=False)

    _style_master(master_path)
    logger.info(f"Master tracker updated: +{len(new_rows)} new row(s) → {master_path}")


# ---------------------------------------------------------------------------
# Workbook builder
# ---------------------------------------------------------------------------

def _write_workbook(
    jobs: List["Job"],
    companies_yaml_path: str,
    xlsx_path: Path,
    run_date: date,
    min_match_score: int = 50,
) -> None:
    df = _jobs_to_df(jobs)

    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        # Sheet 1: All Jobs
        df.to_excel(writer, sheet_name="All Jobs", index=False)

        # Sheet 2: Top Matches
        top = df[df["Match Score"] >= min_match_score].sort_values("Match Score", ascending=False)
        top.to_excel(writer, sheet_name="Top Matches", index=False)

        # Sheet 3: By Company Size
        _write_groupby(df, "Company Size", writer, "By Company Size")

        # Sheet 4: By ATS Platform
        _write_groupby(df, "ATS Platform", writer, "By ATS Platform")

        # Sheet 5: Application Tracker
        tracker_df = _build_tracker_df(df)
        tracker_df.to_excel(writer, sheet_name="Application Tracker", index=False)

        # Sheet 6: By Location
        _write_location_sheet(df, writer)

        # Sheet 7: Company Registry
        _write_company_registry(companies_yaml_path, writer, run_date)

    # Post-process: apply styles
    _style_workbook(xlsx_path)


def _jobs_to_df(jobs: List["Job"]) -> pd.DataFrame:
    rows = []
    for j in jobs:
        rows.append({
            "job_title": j.title,
            "Company": j.company,
            "Profile": j.profile,
            "Company Size": j.company_size_tier,
            "Location": j.location,
            "City": j.city,
            "State": j.state,
            "USA Based": j.usa_based,
            "Remote Type": j.remote_type,
            "Visa Sponsorship": j.visa_sponsorship,
            "Salary Range": j.salary_range or "",
            "job_date_pub": j.date_posted.strftime("%Y-%m-%d %H:%M UTC") if j.date_posted else "",
            "Apply URL": j.apply_url,
            "ATS Platform": j.ats_platform,
            "Required Skills": ", ".join(j.required_skills),
            "Experience Level": j.experience_level,
            "Best Resume": j.best_resume,
            "Match Score": j.match_score,
            "Matched Keywords": ", ".join(j.matched_keywords),
            "Unmatched Keywords": ", ".join(j.unmatched_keywords),
            "Resume Suggestions": j.resume_suggestions,
            "Cross-Day Duplicate": "Yes" if j.cross_day_duplicate else "No",
        })
    return pd.DataFrame(rows, columns=_ALL_JOBS_COLS)


def _write_groupby(df: pd.DataFrame, col: str, writer, sheet_name: str) -> None:
    if df.empty or col not in df.columns:
        pd.DataFrame({"(no data)": []}).to_excel(writer, sheet_name=sheet_name, index=False)
        return

    groups = df.groupby(col, dropna=False)
    all_rows = []
    for group_val, group_df in sorted(groups, key=lambda x: -len(x[1])):
        header = pd.DataFrame({col: [f"=== {group_val} ({len(group_df)} jobs) ==="]})
        all_rows.append(header)
        all_rows.append(group_df[_ALL_JOBS_COLS])
        all_rows.append(pd.DataFrame([{}]))  # blank separator

    if all_rows:
        combined = pd.concat(all_rows, ignore_index=True)
        combined.to_excel(writer, sheet_name=sheet_name, index=False)
    else:
        pd.DataFrame().to_excel(writer, sheet_name=sheet_name, index=False)


def _build_tracker_df(df: pd.DataFrame) -> pd.DataFrame:
    tracker = pd.DataFrame()
    for col in ["job_title", "Company", "Profile", "Location", "Remote Type", "Apply URL",
                "Match Score", "Best Resume", "Resume Suggestions"]:
        tracker[col] = df[col] if col in df.columns else ""
    return tracker[_TRACKER_COLS]


def _write_location_sheet(df: pd.DataFrame, writer) -> None:
    if df.empty:
        pd.DataFrame({"(no data)": []}).to_excel(writer, sheet_name="By Location", index=False)
        return

    total = len(df)
    rows = []

    # Remote breakdown first
    remote_counts = df["Remote Type"].value_counts()
    rows.append({"Region": "--- Remote Types ---", "Count": "", "Pct of Total": ""})
    for rt, cnt in remote_counts.items():
        rows.append({"Region": rt, "Count": cnt, "Pct of Total": f"{cnt/total*100:.1f}%"})

    rows.append({"Region": "", "Count": "", "Pct of Total": ""})

    # US state breakdown
    us_df = df[df["USA Based"] == "Yes"]
    if not us_df.empty:
        state_counts = us_df["State"].value_counts()
        rows.append({"Region": "--- US States ---", "Count": "", "Pct of Total": ""})
        for state, cnt in state_counts.items():
            rows.append({"Region": state or "(unknown state)", "Count": cnt, "Pct of Total": f"{cnt/total*100:.1f}%"})

    pd.DataFrame(rows, columns=_LOCATION_SUMMARY_COLS).to_excel(
        writer, sheet_name="By Location", index=False
    )


def _write_company_registry(companies_path: str, writer, run_date: date) -> None:
    try:
        import yaml
        path = Path(companies_path)
        if path.is_dir():
            companies = []
            for f in sorted(path.glob("*.yaml")):
                with open(f) as fh:
                    data = yaml.safe_load(fh) or {}
                if data and isinstance(data, dict) and data.get("name"):
                    companies.append(data)
        else:
            with open(path) as f:
                data = yaml.safe_load(f) or {}
            companies = data.get("companies", [])
        rows = []
        for c in companies:
            rows.append({
                "Name": c.get("name", ""),
                "Career URL": c.get("career_url", ""),
                "ATS": c.get("ats", ""),
                "ATS Slug": c.get("ats_slug", ""),
                "Size Tier": c.get("size_tier", ""),
                "Industry": ", ".join(c.get("industry", [])),
                "Date Added": c.get("date_added", ""),
            })
        pd.DataFrame(rows).to_excel(writer, sheet_name="Company Registry", index=False)
    except Exception as e:
        logger.warning(f"Could not write Company Registry sheet: {e}")
        pd.DataFrame({"Error": [str(e)]}).to_excel(writer, sheet_name="Company Registry", index=False)


# ---------------------------------------------------------------------------
# Styling helpers
# ---------------------------------------------------------------------------

def _style_workbook(xlsx_path: Path) -> None:
    try:
        wb = load_workbook(xlsx_path)
        for ws in wb.worksheets:
            _style_sheet(ws)
        wb.save(xlsx_path)
    except Exception as e:
        logger.warning(f"Could not apply styles to {xlsx_path}: {e}")


def _style_sheet(ws) -> None:
    # Style header row
    for cell in ws[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER

    # Auto-width columns (approximate)
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        max_len = max(
            (len(str(c.value or "")) for c in col_cells if c.value is not None),
            default=10,
        )
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 60)

    # Style data rows
    for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        fill = _ALT_FILL if row_idx % 2 == 0 else None
        for cell in row:
            if fill:
                cell.fill = fill
            cell.border = _BORDER
            cell.alignment = Alignment(wrap_text=True, vertical="top")

            # Make Apply URL a hyperlink
            if cell.column == _col_index(ws, "Apply URL") and cell.value:
                url = str(cell.value)
                if url.startswith("http"):
                    cell.hyperlink = url
                    cell.font = _LINK_FONT

    # Freeze header row
    ws.freeze_panes = "A2"


def _col_index(ws, header: str) -> int:
    for cell in ws[1]:
        if cell.value == header:
            return cell.column
    return -1


def _style_master(master_path: Path) -> None:
    try:
        wb = load_workbook(master_path)
        for ws in wb.worksheets:
            _style_sheet(ws)
        wb.save(master_path)
    except Exception as e:
        logger.warning(f"Could not style master tracker: {e}")
