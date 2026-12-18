# CLAUDE.md

Guidance for AI coding sessions in this fork. Upstream rules live in
`CONTRIBUTING.md` and `AGENTS.md` (review and regression-test rules: follow them);
this file only records commands and invariants.

## Git workflow
- `origin` = fork (DazzXXX/Medusa), `upstream` = pymedusa/Medusa (push disabled).
- Branch from `upstream/develop`; PRs target `develop`. Rebase on upstream before a PR.
- Conventional commit subjects: `feat(movies): ...`, `fix(docker): ...`, `test(x): ...`.
- Keep fixes, features and Docker changes on separate branches.

## Python
- Setup: `python -m venv .venv && .venv/bin/pip install uv && .venv/bin/uv pip install -r requirements.txt -r test_requirements.txt`
- Tests: `python -m pytest tests -q -n auto`. CI (`.github/workflows/python-backend.yml`) runs
  `uv run pytest tests -vv -n auto --cov=medusa --cov-report=xml` on Python 3.10–3.14, Linux/macOS/Windows.
  Local equivalent without editing pyproject/uv.lock:
  `uv run --no-project --python 3.10 --with-requirements requirements.txt --with-requirements test_requirements.txt pytest tests -n auto --cov=medusa`
- Docker entrypoint behaviour tests are opt-in: `MEDUSA_DOCKER_TESTS=1 python -m pytest tests/test_docker_entrypoint_ownership.py`
- Single module: `python -m pytest tests/test_movie_library.py -q`
- Lint (CI gate, Python 3.10): `flake8 medusa`. Also lint new test files you add.
- Before changing a shared helper, grep every caller and add a regression test per affected
  caller (see AGENTS.md); name the affected callers in the commit message.
- Style: PEP8, max line 160, single quotes, double-quoted docstrings,
  `cryptography` import order, `str.format()` (not f-strings/`%`) for non-log strings.
- Logging: `log = BraceAdapter(logging.getLogger(__name__))`, lazy args:
  `log.info('{name}', {'name': x})`.
- `ext/` and `lib/` are vendored dependencies: do not edit them for features.

## Frontend (themes-default/slim, Vue 2 + webpack)
- CI (Node 26): `yarn install --ignore-scripts`, `yarn lint && yarn lint-css`, `yarn test`, and
  `.github/build-themes-check.sh` (copy into themes-default/slim, `GITHUB_BASE_REF=develop`) which
  fails if committed bundles differ from a fresh build. The script needs `yarn` on PATH.
- Jest sometimes warns "worker process has failed to exit gracefully" on develop too; it is pre-existing.
- Built bundles in `themes/{light,dark}/assets/js` are committed. Branches targeting
  `develop` commit a development build (`yarn dev`); `master` uses `yarn build`.
  Rebuild after any `src/` change and after rebasing branches that touch bundles.

## Docker
- Build: `docker buildx build -t medusa:local .` (Dockerfile needs BuildKit: `COPY --link`).
- Run: `docker compose up -d` (see `docker-compose.yml`), UI on http://localhost:8081.
- Entrypoint: `runscripts/init.docker`; it must `exec` the Python process so SIGTERM reaches it
  (guarded by `tests/test_docker_entrypoint.py`). No PUID/PGID = root, kept for existing installs.
- Never recursively chown media volumes; only empty root-owned mount points are claimed.
- Smoke test: `docker compose up -d --build`, wait for `(healthy)`, `docker compose stop`
  must exit 0 in ~5s (137 means SIGTERM was not delivered). Clean up with `docker compose down`
  and remove `./docker-data`.

## Database
- Main DB migrations: `medusa/databases/main_db.py`, `MAX_DB_VERSION` / minor versions.
  Every migration needs a fresh-DB and an upgrade-from-previous test. Never edit an
  already-released migration.

## Movie support (#3741, milestones #12491-#12495)
- Code: `medusa/movies/` (models, repository, metadata, service), API
  `medusa/server/api/v2/movies.py`, UI `themes-default/slim/src/components/movie*.vue`.
- Design and contracts: `docs/movie-library.md`, `docs/movie-library-api.md`.
- Invariants:
  - Movie tables are independent of TV tables; TV behaviour, parsing defaults and
    search caches must not change. Existing TV tests must stay green.
  - Movie identity is TMDB/IMDb; conflicting identities are errors, never merged silently.
  - Ambiguous release matches are never auto-accepted; every rejection carries a reason.
  - Removing a library entry never deletes files on disk.
  - TMDB token is write-only via the API and uses the existing config encryption.
