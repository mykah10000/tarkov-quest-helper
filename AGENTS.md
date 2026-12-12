# Notes for contributors and coding agents

- Python 3.13 venv at `.venv` (`py -3.13 -m venv .venv`; `pip install -e ".[dev]"`). Run tests with `.venv\Scripts\python -m pytest`.
- `tarkov_helper/models.py` is the shared contract. Don't change existing fields. If you need a new field, add it with a default and say so in your report.
- `tarkov_helper/data/db.py` is the storage contract (SQLite, JSON blobs).
- Each package has one owner. Stay inside your own folders and tests unless your task says otherwise.
- Tests use `tests/fixtures/snapshot.json` (synthetic) and `tests/fixtures/logs/` (synthetic logs). Shared pytest fixtures are in `tests/conftest.py`: `snapshot`, `profile`, `progress`, `log_root`.
- **Anti-cheat rules (hard):**
  - Never read or write game memory, never sniff packets, never inject into or hook the game.
  - Never write to the game's install folder. Logs are opened read-only.
  - Global hotkeys use Win32 `RegisterHotKey`, never keyboard hooks.
  - Never send input to the game.
- Privacy: never commit real account ids or log contents. Test data must be synthetic.
- Network: tarkov.dev (`https://api.tarkov.dev/graphql`, gameMode `regular`), Fandom `api.php`. Don't scrape tarkov-market.com. Unit tests must not hit the network; mock `httpx`.
