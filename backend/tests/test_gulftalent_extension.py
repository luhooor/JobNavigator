"""Tests for GulfTalent Chrome extension ingest (POST /api/jobs/gulftalent-import,
save-from-extension location/source handling, and BOARD_HOSTS classification)."""
import json
from types import SimpleNamespace

import pytest

from backend.models.db import Job, ScrapeLog, Search, Setting
from backend.scraper._shared.link_kinds import BOARD, link_kind


@pytest.fixture
def _no_h1b(monkeypatch):
    import backend.analyzer.h1b_checker as h1b

    async def _noop(job, db=None, **kw):
        return None

    async def _noop_resolve(db, company, **kw):
        return None

    monkeypatch.setattr(h1b, "check_job_h1b", _noop)
    monkeypatch.setattr(h1b, "resolve_company_h1b", _noop_resolve)


def _ext_search(db, exclude=None, include=None):
    s = Search(
        name="Extension",
        search_mode="extension",
        active=True,
        title_include_keywords=include or [],
        title_exclude_keywords=exclude or [],
        company_filter=[],
        company_exclude=[],
        auto_scoring_depth="off",
    )
    db.add(s)
    db.commit()
    return s


def _fake_request(payload):
    async def _json():
        if isinstance(payload, Exception):
            raise payload
        return payload

    return SimpleNamespace(json=_json)


def test_gulftalent_is_classified_as_board_host():
    assert link_kind("https://www.gulftalent.com/uae/jobs/software-qa-engineer-576865", None) == BOARD
    assert link_kind("https://gulftalent.com/saudi-arabia/jobs/sdet-991122", None) == BOARD


@pytest.mark.asyncio
async def test_save_from_extension_accepts_location_and_gulftalent_source(test_db, _no_h1b):
    from backend.api.routes_jobs import save_from_extension

    _ext_search(test_db)
    out = await save_from_extension(
        {
            "title": "Software QA Engineer",
            "company": "Careem",
            "url": "https://www.gulftalent.com/uae/jobs/software-qa-engineer-576865",
            "location": "Dubai, UAE",
            "description": "Java, Selenium, and Rest Assured automation testing.",
            "source": "gulftalent_extension",
        },
        db=test_db,
    )
    assert out["saved"] is True
    job = test_db.query(Job).filter(Job.title == "Software QA Engineer").one()
    assert job.source == "gulftalent_extension"
    assert job.location == "Dubai, UAE"


@pytest.mark.asyncio
async def test_save_from_extension_ignores_unknown_source(test_db, _no_h1b):
    from backend.api.routes_jobs import save_from_extension

    _ext_search(test_db)
    await save_from_extension(
        {
            "title": "QA Engineer",
            "company": "Acme",
            "url": "https://acme.test/jobs/1",
            "source": "arbitrary_untrusted",
        },
        db=test_db,
    )
    job = test_db.query(Job).filter(Job.title == "QA Engineer").one()
    assert job.source == "extension"


@pytest.mark.asyncio
async def test_gulftalent_import_ingests_dedups_filters_and_logs(test_db, _no_h1b):
    from backend.api.routes_jobs import gulftalent_import

    test_db.add(Setting(key="title_exclude_global", value=json.dumps(["intern", "qc"])))
    test_db.commit()
    _ext_search(test_db)

    req = _fake_request({
        "jobs": [
            {
                "title": "QA Automation Engineer",
                "company": "Noon",
                "url": "https://www.gulftalent.com/uae/jobs/qa-automation-engineer-500001",
                "location": "Dubai, UAE",
                "description": "Java Selenium Rest Assured automation.",
            },
            {
                "title": "Software QA Engineer",
                "company": "",
                "url": "https://www.gulftalent.com/qatar/jobs/software-qa-engineer-500002",
                "location": "Doha, Qatar",
                "description": "",
            },
            # Duplicate within the same batch -> skipped
            {
                "title": "QA Automation Engineer",
                "company": "Noon",
                "url": "https://www.gulftalent.com/uae/jobs/qa-automation-engineer-500001",
            },
            # Filtered by global title exclude ("qc")
            {
                "title": "Civil QA/QC Engineer",
                "company": "BuildCo",
                "url": "https://www.gulftalent.com/uae/jobs/civil-qa-qc-engineer-500003",
                "location": "Abu Dhabi, UAE",
            },
            # Non-GulfTalent URL -> skipped
            {
                "title": "QA Engineer",
                "company": "Other",
                "url": "https://notgulftalent.example/jobs/12345",
            },
        ]
    })

    res = await gulftalent_import(req, db=test_db)
    assert res == {"received": 5, "new": 2, "duplicates": 0, "filtered": 1, "skipped": 2}

    kept = test_db.query(Job).filter(Job.status == "new").all()
    assert len(kept) == 2
    assert {j.company for j in kept} == {"Noon", "Confidential (GulfTalent)"}
    assert all(j.source == "gulftalent_extension" for j in kept)

    ignored = test_db.query(Job).filter(Job.status == "ignored").one()
    assert ignored.title == "Civil QA/QC Engineer"

    log = test_db.query(ScrapeLog).filter(ScrapeLog.source == "gulftalent_extension").one()
    assert log.new_jobs == 2
    assert log.jobs_found == 3

    # Re-importing the second job with a full description counts as duplicate and backfills description
    req2 = _fake_request({
        "jobs": [
            {
                "title": "Software QA Engineer",
                "company": "Confidential (GulfTalent)",
                "url": "https://www.gulftalent.com/qatar/jobs/software-qa-engineer-500002",
                "location": "Doha, Qatar",
                "description": "Full backfilled description with Selenium and Appium.",
            }
        ]
    })
    res2 = await gulftalent_import(req2, db=test_db)
    assert res2 == {"received": 1, "new": 0, "duplicates": 1, "filtered": 0, "skipped": 0}
    updated = test_db.query(Job).filter(Job.url.like("%500002")).one()
    assert "Appium" in (updated.description or "")


@pytest.mark.asyncio
async def test_gulftalent_import_rejects_bad_payloads(test_db):
    from fastapi import HTTPException
    from backend.api.routes_jobs import gulftalent_import

    with pytest.raises(HTTPException) as exc1:
        await gulftalent_import(_fake_request(ValueError("bad json")), db=test_db)
    assert exc1.value.status_code == 422

    with pytest.raises(HTTPException) as exc2:
        await gulftalent_import(_fake_request({"jobs": "not-a-list"}), db=test_db)
    assert exc2.value.status_code == 422
