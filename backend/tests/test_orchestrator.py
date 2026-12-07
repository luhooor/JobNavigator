"""Tests for orchestrator.py — entry-point dispatch."""
import pytest
from unittest.mock import AsyncMock, MagicMock


def test_orchestrator_exposes_run_all():
    from backend.scraper import orchestrator
    assert hasattr(orchestrator, "run_all")


def test_orchestrator_exposes_run_search():
    from backend.scraper import orchestrator
    assert hasattr(orchestrator, "run_search")


def test_orchestrator_exposes_run_company():
    from backend.scraper import orchestrator
    assert hasattr(orchestrator, "run_company")


@pytest.mark.asyncio
async def test_run_search_dispatches_keyword(monkeypatch):
    """search_mode='keyword' routes to sources.jobspy."""
    called = {"src": None}

    async def fake_jobspy(search, proxy_url=None):
        called["src"] = "jobspy"
        return {"jobs_found": 0, "new_jobs": 0, "error": None, "duration": 0}

    monkeypatch.setattr("backend.scraper.sources.jobspy.run", fake_jobspy)

    class FakeSearch:
        id = "s-1"
        search_mode = "keyword"

    from backend.scraper.orchestrator import run_search
    await run_search(FakeSearch())
    assert called["src"] == "jobspy"


@pytest.mark.asyncio
async def test_run_search_rejects_legacy_url_mode():
    """The legacy `url` search mode was removed — it is now an unknown mode."""
    class FakeSearch:
        id = "s-1"; search_mode = "url"; direct_url = "https://example.com/jobs"

    from backend.scraper import orchestrator
    assert orchestrator._search_mode_is_valid(FakeSearch()) is False
    with pytest.raises(ValueError):
        await orchestrator.run_search(FakeSearch())


@pytest.mark.asyncio
async def test_run_search_dispatches_levelsfyi(monkeypatch):
    called = {"src": None}
    async def fake_levels(search):
        called["src"] = "levels_fyi"; return {}
    monkeypatch.setattr("backend.scraper.sources.levelsfyi.run", fake_levels)

    class FakeSearch:
        id = "s-1"; search_mode = "levels_fyi"

    from backend.scraper.orchestrator import run_search
    await run_search(FakeSearch())
    assert called["src"] == "levels_fyi"


@pytest.mark.asyncio
async def test_run_search_dispatches_linkedin_personal(monkeypatch):
    called = {"src": None}
    async def fake_li(search):
        called["src"] = "linkedin_personal"; return {}
    monkeypatch.setattr("backend.scraper.sources.linkedin_personal.run", fake_li)

    class FakeSearch:
        id = "s-1"; search_mode = "linkedin_personal"

    from backend.scraper.orchestrator import run_search
    await run_search(FakeSearch())
    assert called["src"] == "linkedin_personal"


@pytest.mark.asyncio
async def test_run_search_dispatches_jobright(monkeypatch):
    called = {"src": None}
    async def fake_jr(search):
        called["src"] = "jobright"; return {}
    monkeypatch.setattr("backend.scraper.sources.jobright.run", fake_jr)

    class FakeSearch:
        id = "s-1"; search_mode = "jobright"

    from backend.scraper.orchestrator import run_search
    await run_search(FakeSearch())
    assert called["src"] == "jobright"


@pytest.mark.asyncio
async def test_run_search_linkedin_extension_is_noop(monkeypatch):
    """linkedin_extension has no scraper — jobs arrive via POST /api/jobs/linkedin-import."""
    class FakeSearch:
        id = "s-1"; search_mode = "linkedin_extension"

    from backend.scraper.orchestrator import run_search
    result = await run_search(FakeSearch())
    # Should return without raising; result should indicate no scrape happened
    assert result is not None
    assert result.get("jobs_found", 0) == 0


@pytest.mark.asyncio
async def test_run_search_raises_on_unknown_mode():
    class FakeSearch:
        id = "s-1"; search_mode = "unknown_mode"

    from backend.scraper.orchestrator import run_search
    with pytest.raises(ValueError):
        await run_search(FakeSearch())


@pytest.mark.asyncio
async def test_run_company_delegates_to_company_pages(monkeypatch):
    called = {"name": None}

    async def fake_scrape(company, shared_browser=None):
        called["name"] = company.name
        return {"jobs_found": 0, "new_jobs": 0}

    monkeypatch.setattr(
        "backend.scraper.sources.company_pages.scrape_single_career_page",
        fake_scrape,
    )

    class FakeCompany:
        name = "Acme"
        scrape_urls = ["https://x.com"]

    from backend.scraper.orchestrator import run_company
    await run_company(FakeCompany())
    assert called["name"] == "Acme"


@pytest.mark.asyncio
async def test_run_search_cancels_a_search_that_never_returns(monkeypatch):
    """A source that hangs must fail: the scheduler runs one scrape at a time."""
    import asyncio
    from backend.scraper import orchestrator
    cancelled = []

    async def hangs(search):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    monkeypatch.setattr("backend.scraper.sources.levelsfyi.run", hangs)
    monkeypatch.setattr(orchestrator, "search_timeout_minutes", lambda: 0.001)

    class FakeSearch:
        id = "s-1"; search_mode = "levels_fyi"

    with pytest.raises(RuntimeError, match="did not finish"):
        await orchestrator.run_search(FakeSearch())
    assert cancelled == [1]


@pytest.mark.parametrize("raw, expected", [(None, 360), ("90", 90), ("0", 1), ("x", 360)])
def test_search_timeout_minutes_reads_the_environment(monkeypatch, raw, expected):
    from backend.scraper import orchestrator
    if raw is None:
        monkeypatch.delenv("JN_SEARCH_TIMEOUT_MINUTES", raising=False)
    else:
        monkeypatch.setenv("JN_SEARCH_TIMEOUT_MINUTES", raw)
    assert orchestrator.search_timeout_minutes() == expected


@pytest.mark.asyncio
async def test_run_all_paces_linkedin_targets_and_backs_off_on_429(test_db, monkeypatch):
    """Consecutive LinkedIn JobSpy targets pause by pacing_seconds, and back off by
    cooldown_seconds (escalating on streaks, resetting on clean runs) after a 429."""
    from backend.models.db import Search
    from backend.scraper import orchestrator

    monkeypatch.setenv("JN_LINKEDIN_PACING_SECONDS", "10")
    monkeypatch.setenv("JN_LINKEDIN_429_COOLDOWN_SECONDS", "30")

    s1 = Search(name="S1", search_mode="keyword", sources=["indeed", "linkedin"],
                search_term="QA", country="indonesia", active=True)
    s2 = Search(name="S2", search_mode="keyword", sources=["indeed", "linkedin"],
                search_term="QA", country="malaysia", active=True)
    s3 = Search(name="S3", search_mode="keyword", sources=["indeed", "linkedin"],
                search_term="QA", country="singapore", active=True)
    s4 = Search(name="S4", search_mode="keyword", sources=["indeed", "linkedin"],
                search_term="QA", country="uk", active=True)
    test_db.add_all([s1, s2, s3, s4])
    test_db.commit()

    # S1: clean -> pause 10s before S2
    # S2: 429 -> pause 30s before S3
    # S3: 429 (streak=2) -> pause 60s before S4
    # S4: clean
    outcomes = {
        "S1": {"jobs_found": 5, "new_jobs": 0, "error": None, "duration": 1.0,
               "source_breakdown": {"linkedin": {"seen": 5, "new": 0, "returned": 5}}},
        "S2": {"jobs_found": 0, "new_jobs": 0, "error": None, "duration": 1.0,
               "source_breakdown": {"linkedin": {"seen": 0, "new": 0, "error": "429", "returned": 0}}},
        "S3": {"jobs_found": 0, "new_jobs": 0, "error": None, "duration": 1.0,
               "source_breakdown": {"linkedin": {"seen": 0, "new": 0, "error": "429", "returned": 0}}},
        "S4": {"jobs_found": 5, "new_jobs": 0, "error": None, "duration": 1.0,
               "source_breakdown": {"linkedin": {"seen": 5, "new": 0, "returned": 5}}},
    }

    async def fake_run_search(search, proxy_url=None, shared=None):
        return outcomes[search.name]

    async def fake_companies(**kw):
        return {}

    now_t = [100.0]
    slept = []

    async def fake_sleep(secs):
        slept.append(round(secs, 1))
        now_t[0] += secs

    monkeypatch.setattr(orchestrator, "run_search", fake_run_search)
    monkeypatch.setattr("backend.scraper.sources.company_pages.scrape_career_pages", fake_companies)
    monkeypatch.setattr(orchestrator.time, "monotonic", lambda: now_t[0])
    monkeypatch.setattr(orchestrator.asyncio, "sleep", fake_sleep)

    await orchestrator.run_all(force=True)
    assert slept == [10.0, 30.0, 60.0]
