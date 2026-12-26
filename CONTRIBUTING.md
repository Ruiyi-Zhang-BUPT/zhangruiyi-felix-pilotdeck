# Contributing

Thanks for your interest. This repository is an ACPs-R v0.1 research prototype; small,
well-scoped changes with tests are welcome.

## Local checks

Run the repository's test suite before opening a PR (see `README.md`). For the shared core:

```bash
python -m pytest -o addopts= -q
```

## Ground rules

- Use **synthetic data only**; never add real user personal data, tokens, credentials or local absolute paths.
- Respect the boundary statements: v0.1 is not production-ready and does not claim compliance certification.
- Add tests for behaviour changes; keep public interfaces documented.
- Update specs/evidence when public behaviour or governance obligations change.

## Licensing

By contributing you agree the contribution is licensed under Apache-2.0 (see `LICENSE`).
