"""Tests for sources/jobspy.py — JobSpy multi-board keyword scrape entry point."""
import pytest
from unittest.mock import AsyncMock, MagicMock


def test_sources_jobspy_exposes_run():
    """Module has a `run` function as its public entry point."""
    from backend.scraper.sources import jobspy
    assert hasattr(jobspy, "run")


@pytest.mark.asyncio
async def test_run_handles_empty_sources():
    """Search with no `sources` configured returns an error dict without raising."""
    from backend.scraper.sources.jobspy import run

    class FakeSearch:
        id = "s-1"
        name = "Empty Search"
        sources = []
        title_include_keywords = []
        title_exclude_keywords = []
        company_exclude = []
        location = None
        distance = None
        max_results = 50
        hours_old = 168
        require_salary = False

    result = await run(FakeSearch())
    assert isinstance(result, dict)
    assert "jobs_found" in result or "error" in result


def test_structured_arrangement_reads_only_tagged_boards():
    """Indeed, Glassdoor and ZipRecruiter tag remote themselves (jobspy 1.4.1); LinkedIn and Google guess."""
    from backend.scraper.sources.jobspy import _structured_arrangement

    assert _structured_arrangement({"is_remote": True}, "indeed") is True
    assert _structured_arrangement({"is_remote": True}, "glassdoor") is True
    assert _structured_arrangement({"is_remote": True}, "zip_recruiter") is True
    assert _structured_arrangement({"is_remote": True}, "linkedin") is None
    assert _structured_arrangement({"is_remote": True}, "google") is None
    # False is "not tagged remote", not "on-site"
    assert _structured_arrangement({"is_remote": False}, "indeed") is None
    assert _structured_arrangement({"is_remote": float("nan")}, "indeed") is None
    assert _structured_arrangement({"work_from_home_type": "Hybrid", "is_remote": False}, "naukri") == "Hybrid"


def test_retry_linkedin_429_recovers_partial_results_and_clears_error(monkeypatch):
    """When LinkedIn hits 429 after returning page 1, retry LinkedIn alone from that offset."""
    import pandas as pd
    from backend.scraper.sources import jobspy

    monkeypatch.setenv("JN_LINKEDIN_429_RETRY_SECONDS", "12")
    slept = []
    monkeypatch.setattr(jobspy.time, "sleep", lambda s: slept.append(s))

    initial = pd.DataFrame([
        {"site": "indeed", "job_url": "https://indeed.com/1", "title": "QA 1"},
        {"site": "linkedin", "job_url": "https://linkedin.com/jobs/view/1", "title": "QA 2"},
        {"site": "linkedin", "job_url": "https://linkedin.com/jobs/view/2", "title": "QA 3"},
    ])
    calls = []

    def fake_scrape(**kw):
        calls.append(kw)
        df = pd.DataFrame([
            {"site": "linkedin", "job_url": "https://linkedin.com/jobs/view/2", "title": "QA 3 dup"},
            {"site": "linkedin", "job_url": "https://linkedin.com/jobs/view/3", "title": "QA 4"},
        ])
        df.attrs["errors"] = {}
        return df

    merged, errors = jobspy._retry_linkedin_429(
        fake_scrape,
        {"site_name": ["indeed", "linkedin"], "results_wanted": 10},
        initial,
        {"linkedin": "429"},
    )
    assert slept == [12.0]
    assert len(calls) == 1
    assert calls[0]["site_name"] == ["linkedin"]
    assert calls[0]["offset"] == 2
    assert calls[0]["results_wanted"] == 8
    assert errors == {}
    assert list(merged["job_url"]) == [
        "https://indeed.com/1",
        "https://linkedin.com/jobs/view/1",
        "https://linkedin.com/jobs/view/2",
        "https://linkedin.com/jobs/view/3",
    ]


def test_retry_linkedin_429_keeps_error_when_retry_also_rate_limited(monkeypatch):
    import pandas as pd
    from backend.scraper.sources import jobspy

    monkeypatch.setenv("JN_LINKEDIN_429_RETRY_SECONDS", "5")
    monkeypatch.setattr(jobspy.time, "sleep", lambda s: None)

    initial = pd.DataFrame(columns=["site", "job_url", "title"])

    def fake_scrape(**kw):
        df = pd.DataFrame([{"site": "linkedin", "job_url": "https://linkedin.com/jobs/view/9", "title": "QA"}])
        df.attrs["errors"] = {"linkedin": "429 Too Many Requests"}
        return df

    merged, errors = jobspy._retry_linkedin_429(
        fake_scrape,
        {"site_name": ["linkedin"], "results_wanted": 20},
        initial,
        {"linkedin": "429"},
    )
    assert len(merged) == 1
    assert errors == {"linkedin": "429"}


def test_retry_linkedin_429_skips_when_disabled_or_not_429(monkeypatch):
    import pandas as pd
    from backend.scraper.sources import jobspy

    called = []

    def fake_scrape(**kw):
        called.append(kw)
        return pd.DataFrame()

    # Disabled (0)
    monkeypatch.setenv("JN_LINKEDIN_429_RETRY_SECONDS", "0")
    _, err = jobspy._retry_linkedin_429(fake_scrape, {"site_name": ["linkedin"]}, pd.DataFrame(), {"linkedin": "429"})
    assert called == [] and err == {"linkedin": "429"}

    # Non-429 error
    monkeypatch.setenv("JN_LINKEDIN_429_RETRY_SECONDS", "10")
    _, err = jobspy._retry_linkedin_429(fake_scrape, {"site_name": ["linkedin"]}, pd.DataFrame(), {"linkedin": "503"})
    assert called == [] and err == {"linkedin": "503"}
