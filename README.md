# Tarkov Quest Helper

A companion app for **Escape from Tarkov (PvP)** that plans quests raid by raid.

- **Route planner**: packs as many quest objectives as possible into one raid on one map. Each raid is written as a numbered trip with a "bring" list and `[Quest]` tags.
- **Found-in-raid checklist**: shows every item you need to find or hand over, with need vs have.
- **Shopping advisor**: says which keys and items to buy now for your budget, comparing trader and flea prices.
- **Auto-tracking from game logs**: reads the game's log files (read-only). No memory reading, packet sniffing or injection.
- **Optional screen OCR**: reads your level and roubles, and the progress counts on a trader's Tasks screen.
- **Raid card**: an always-on-top window for the current raid, shown and hidden with a hotkey (needs the game in borderless windowed mode).

Data comes from the [tarkov.dev API](https://tarkov.dev/api/) (free) and the [EFT Fandom wiki](https://escapefromtarkov.fandom.com/) (CC BY-NC-SA).

## Status
Work in progress. See `docs/` once it exists.

## Dev setup
```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

`tests/fixtures/snapshot.json` is a **small synthetic dataset** for tests (real quest names, simplified objectives and prices). Regenerate it with `python tests/fixtures/make_snapshot.py`.
