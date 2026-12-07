# JobNavigator

Self-hosted, multi-account job-hunt automation: scrapes career pages (13 ATS handlers) and job
boards, scores jobs against résumés with an LLM, tailors résumés and cover letters, auto-fills and
tracks applications. Python 3.12 / FastAPI / SQLAlchemy / Playwright backend, React 18 + Vite
frontend, Chrome MV3 extension, PostgreSQL 16, under Docker Compose behind Caddy on `:80`.

## Layout

| Path | What |
|---|---|
| `backend/main.py` | FastAPI app; every router registered here |
| `backend/api/routes_<resource>.py` | One `router` per resource |
| `backend/models/db.py` | The **only** models module — no per-model files |
| `backend/scraper/` | `ats/` handlers, `sources/` boards, `_shared/` helpers, `search_modes.py` (source registry) |
| `backend/accounts/` | Multi-tenancy: `context`, `scoping`, `owned`, `settings`, `auth` |
| `backend/{resume,cover_letter}_templates/` | Folder-per-template, rediscovered every request |
| `frontend/src/` | `App.jsx`, `Shell.jsx`, `ui.jsx` (primitive layer), `theme.css` (tokens), `screens/`, `__tests__/` |

## Dev environment

Everything runs through Docker Compose: the backend is volume-mounted **without** hot reload, the frontend is compiled into its image.

```bash
cp .env.example .env
docker compose up --build -d                       # http://localhost, blank API key first run
docker compose restart backend                     # after any .py change
docker compose up -d --build --no-deps frontend    # after any frontend/src change
```

Ports: Caddy `80`/`443`, backend `127.0.0.1:8000`, db `127.0.0.1:5432`; the frontend publishes none.

### This machine: native run, no Docker

Docker is not installed here. The stack runs natively instead — PostgreSQL 16 as the Windows
service `postgresql-x64-16`, the backend from `.venv`, Vite for the frontend (HMR). Use `.\dev.ps1`
(PowerShell) as the primary launcher on this machine (`dev.sh` is the bash equivalent).

```powershell
.\dev.ps1          # Postgres check + agy runner :8001 + uvicorn :8000 + Vite :5173; Ctrl+C stops all
```

Ctrl+C stops both; if one dies on its own the other keeps running, so a backend restart does not
take the dashboard down (an open tab with a dead Vite/API shows "Backend unreachable" in the rail).

Dashboard is **http://127.0.0.1:5173** (Vite proxies `/api` to `:8000`); API alone is
`http://127.0.0.1:8000/health`. `.env` holds `DATABASE_URL` for the local cluster and
`ALLOWED_ORIGINS` (must include `http://localhost:5173`). Do **not** put `JN_RUNNER_MANAGEMENT`
in `.env`: the code already defaults to off, and `load_dotenv()` re-injects the variable after
`conftest.py` pops it, which makes `test_runner_management.py` answer 409 where it expects 422.

```bash
net start postgresql-x64-16                     # if the service is down (elevated shell)
./.venv/Scripts/python.exe -m pytest backend/tests -q -m 'not live'   # tests, no Docker needed
```

## Build & test

```bash
# backend tests (canonical: in the container)
docker compose exec -T backend sh -c "cd /app && python -m pytest backend/tests -q -p no:cacheprovider -m 'not live'"

# backend tests, CI-equivalent on a host
pip install -r backend/requirements.txt
DATABASE_URL=sqlite:///:memory: pytest backend/tests/ --tb=short

bash tests/tools/fe-test.sh            # frontend Vitest; args forward to `vitest run`
bash tests/tools/fe-test.sh time       # only files matching "time"
bash tests/tools/fe-test.sh --fresh    # wipe the node_modules volume, reinstall

python tests/tools/stylelint.py        # style gate — must print "0 findings"

JN_BACKEND=jobnavigator-backend-1 bash tests/e2e/run.sh [case-filter]   # Playwright e2e

ruff check backend/ --select=E9,F63,F7,F82   # lint, exactly as CI runs it
```

`pytest.ini` sets `asyncio_mode = auto`, so plain `async def test_...` works. `live` and `real_workday_client` markers are opt-in; tests mock Playwright, Anthropic and httpx — no API keys.

## Conventions

**Multi-tenancy is not optional.** Owned models carry `account_id`; ordinary ORM queries filter and
stamp automatically. Raw SQL, `text()` and `Session.get` bypass that — load by id with
`get_owned_or_404(db, Model, id)` (`backend/accounts/owned.py`), `owned_id_or_404` for ids in request
bodies. Read settings with `get_setting(db, key, default)`, never `Setting.key == ...`. A new key needs
a value in `DEFAULT_SETTINGS` (`backend/seed.py`) *and* a section in `_SECTIONS`
(`backend/accounts/settings.py`); unlisted keys are owner-only.

**Frontend.** Compose screens from the primitives in `ui.jsx`; colour/font/radius/shadow only via
`theme.css` tokens. Feedback through `useToasts`, destruction through `ConfirmDialog`. The `.jn-v2`
root class and `v2-*` hover hooks are historical names but load-bearing in `theme.css` — never rename
them. See `frontend/src/DESIGN-SYSTEM.md`.

**Tests** live in `backend/tests/test_<area>.py` and ship with the change, running under `MT_STRICT=1`
(`conftest.py`): a query on an account-owned model with no account context raises instead of falling
back to the owner.

**Commits** are plain descriptive sentences, usually `Area: what changed and why` — no
conventional-commit prefixes. One topic per PR. Note user-visible changes under `[Unreleased]` in
`CHANGELOG.md`.

**Adding a source / ATS / template** has a numbered recipe in `CONTRIBUTING.md`. A new source also needs
a `SearchMode` row in `backend/scraper/search_modes.py` **and** `frontend/src/searchModes.js` (their
equality is asserted by `backend/tests/test_search_modes.py`), plus badge colours in `theme.css`.

**Adding an LLM provider** touches four tables that must agree: `_LLM_PROVIDERS` (`backend/seed.py`,
value validation), `PROVIDER_KEY_SETTINGS` (`backend/accounts/settings.py`), `_KEYED_PROVIDERS` +
the `_dispatch` branch (`backend/analyzer/llm_client.py`), and `PROVIDERS`/`PROVIDER_KEY`/
`SEARCHABLE` (`frontend/src/screens/Settings.jsx`). A keyed provider also gets a `/models` fetcher in
`backend/api/routes_llm.py`. The `custom` provider (any OpenAI-compatible base URL) is the worked
example.

## Pitfalls

- Docker is not installed on this machine, so everything above that goes through `docker compose`
  fails: `tests/tools/fe-test.sh`, `tests/tools/gate.sh` and `tests/e2e/run.sh` hardcode
  `C:\Program Files\Docker\Docker\resources\bin\docker.exe`. Use `.\dev.ps1` and the `.venv`
  instead (see "This machine" above); only the e2e suite genuinely needs the containers.
  Host `python3.13` runs the backend, but `.venv` must be used — the Hermes `python` is 3.14 and has
  none of the pinned deps.
- `tests/e2e/run.sh` defaults `JN_BACKEND` to `jtrakproject-backend-1`, a stale name from another
  project. Compose derives the real name from the folder: pass `JN_BACKEND=jobnavigator-backend-1`.
- Under Docker, `frontend/node_modules` on the host is an empty mount point and the real modules live in
  the `jn_fe_node_modules` volume; with the native run `npm install` writes a real `node_modules` on the
  host. Never add a `package-lock.json` — the tooling passes `--no-package-lock` on purpose so image
  builds and tests resolve the same ranges.
- With two or more accounts the API key alone selects none; requests answer `401 account_required`
  until an `X-Account-Token` from `POST /api/auth/verify-pin` travels with `X-API-Key`.
- `backend/*_templates/garamond/`, `frontend/src/design-base/` and most of `docs/` are git-ignored on
  purpose (licensed fonts, local design lab). Their absence is correct; `garamond_alt/` is the public
  equivalent. `extension/lib/` is tracked source, not build output.
- A full backend run is ~3.4k tests — target a file while iterating. A route that is genuinely
  install-wide must be listed in `backend/tests/mt_leak_allowlist.py` with a reason, or
  `test_mt_leaks.py` fails.
- Two tests fail on this machine for environment reasons only, never for code:
  `test_salary_extractor.py::test_pathological_input_stays_fast[…]` errors because pytest sets
  `PYTEST_CURRENT_TEST` to the node id, and that parametrized id is ~1000 tabs — past the Windows
  32,767-character environment-variable limit (Ubuntu CI passes). Everything else in the suite is
  green; a run ends `1 failed, 2 errors` (same test) and that is the expected baseline here.
- **Do not pass `--reload` to `uvicorn` on Windows.** On Windows, `uvicorn --reload` switches to
  `WindowsSelectorEventLoopPolicy`, which lacks `asyncio.create_subprocess_exec` and breaks
  Playwright (PDF export, scraping) with `NotImplementedError`. Both `dev.ps1` and `dev.sh` omit
  `--reload`, so restart `.\dev.ps1` after editing `backend/`.
- One frontend test fails for a locale reason: `settingsAccounts.test.jsx › countsLine` expects
  `1,204` but the Indonesian regional setting renders `1.204`. `TZ`/`LANG` in the shell do not
  override Node's ICU default on Windows; CI passes with an en-US locale.
