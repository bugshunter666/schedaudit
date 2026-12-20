# Changelog

## 0.2.2 — 2026-12-20

Version string only.

- `schedaudit/__init__.py` now carries the same version as `pyproject.toml`. 0.2.1 bumped the
  packaging metadata but not `__version__`, so the published 0.2.1 printed `schedaudit 0.2.0`
  at runtime, and the two README examples carried the same stale line.
- No behaviour change: the 0.2.1 fix below is untouched.

## 0.2.1 — 2026-12-20

- Survive numeric timer timestamps from systemd.

## 0.2.0 — 2026-12-20

- First release: audit the scheduled jobs on this machine for dead commands, failing timers and
  duplicates, with exit 0 when nothing is found, 1 when something is, and 3 for usage.
