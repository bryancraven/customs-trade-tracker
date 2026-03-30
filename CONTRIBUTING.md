# Contributing

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-test.txt
cp .env.example .env
```

## Checks

```bash
python -m compileall .
pytest -q tests
```

## Expectations

- Keep credentials and real datasets out of the repo.
- Prefer environment variables and `.env.example` updates over hardcoded paths.
- Update `README.md` and deployment docs when runtime behavior changes.
