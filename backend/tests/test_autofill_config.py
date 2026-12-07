from backend.models.db import Setting, Persona


def _seed(test_db):
    test_db.add(Setting(key="dashboard_api_key", value=""))
    test_db.commit()
    from backend.seed import seed_settings, seed_persona
    seed_settings(test_db)
    seed_persona(test_db)


def test_config_returns_projected_answers_and_dicts(api_client, test_db):
    _seed(test_db)
    p = test_db.query(Persona).filter(Persona.id == 1).first()
    p.demographics = {"gender": "male", "veteran_status": "not_protected_veteran",
                      "decline_demographics": True}
    p.work_auth = {"authorized_us": True}
    test_db.commit()

    resp = api_client.get("/api/autofill/config")
    assert resp.status_code == 200
    data = resp.json()
    # decline_self_id comes from the Persona's own decline_demographics checkbox, not a separate setting.
    assert data["answers"]["gender"] == "male"
    assert data["answers"]["authorized_us"] is True
    assert data["decline_self_id"] is True
    assert "veteran_status" in data["field_patterns"]
    assert data["option_synonyms"]["_bool"]["true"] == ["yes", "true"]
    assert data["schema"]["gender"]["kind"] == "enum"


def test_decline_flag_follows_persona_checkbox(api_client, test_db):
    _seed(test_db)
    p = test_db.query(Persona).filter(Persona.id == 1).first()
    p.demographics = {"gender": "male"}          # checkbox left off
    test_db.commit()
    assert api_client.get("/api/autofill/config").json()["decline_self_id"] is False

    p.demographics = {"gender": "male", "decline_demographics": True}
    test_db.commit()
    assert api_client.get("/api/autofill/config").json()["decline_self_id"] is True


def test_config_projects_experience_and_education(api_client, test_db):
    _seed(test_db)
    p = test_db.query(Persona).filter(Persona.id == 1).first()
    p.resume_content = {
        "experience": [
            {
                "company": "Acme Corp",
                "title": "QA Engineer",
                "location": "Remote",
                "date": "Jan 2022 – Present",
                "description": "Owned automated testing.",
                "bullets": ["Built Playwright suite", "Cut regressions by 40%"],
            },
        ],
        "education": [
            {
                "school": "State University",
                "degree": "B.S. in Computer Science",
                "years": "2016 - 2020",
            },
        ],
    }
    test_db.commit()

    data = api_client.get("/api/autofill/config").json()
    assert len(data["experience"]) == 1
    exp = data["experience"][0]
    assert exp["company"] == "Acme Corp"
    assert exp["title"] == "QA Engineer"
    assert exp["start_month"] == "January"
    assert exp["start_year"] == "2022"
    assert exp["current"] is True
    assert exp["end_year"] == ""
    assert "Owned automated testing." in exp["summary"]
    assert "- Built Playwright suite" in exp["summary"]

    assert len(data["education"]) == 1
    edu = data["education"][0]
    assert edu["school"] == "State University"
    assert edu["degree"] == "B.S."
    assert edu["major"] == "Computer Science"
    assert edu["start_year"] == "2016"
    assert edu["end_year"] == "2020"
    assert edu["current"] is False
