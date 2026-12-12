# Tarkov Quest Helper

A companion app for **Escape from Tarkov (PvP)** that plans your quests raid by raid. The format follows B0aty's HCIM guide: numbered raids, a **Bring** list before each raid, and steps tagged with `[Quest name]`.

- **Route**: stacks as many quest objectives as it can into one raid on one map. It plans the next N raids and re-plans whenever your progress changes.
- **FIR items**: every item you need to find in raid or hand over, with need vs have.
- **Shopping**: keys and items to buy now for your roubles, trader vs flea prices, and a list of items not to sell.
- **Raid card**: a small always-on-top window for the current raid. `Ctrl+Shift+H` shows or hides it. It has a click-through mode, and the tray icon can also toggle it.
- **Auto-tracking**: reads the game's own log files (read-only) to tick off quests started, completed or failed, and switches the raid card to the map you load into. On first run it also backfills your progress from logs since the wipe date.
- **Optional screen OCR**:
  - `Ctrl+Shift+P` reads your level and roubles.
  - `Ctrl+Shift+T` reads a trader's Tasks screen (e.g. "Salewa 1/3", "Eliminate Scavs 4/15") and updates counts.
  - You always confirm before anything is saved.

## Anti-cheat stance
The app never reads game memory, never sniffs packets, never injects into or hooks the game, never sends input to the game, and never writes to the game folder. It uses only:
- web APIs;
- the log files the game writes to disk (the same approach as TarkovMonitor);
- a normal always-on-top window;
- screenshots taken when you press a button or hotkey.

Hotkeys use the Windows `RegisterHotKey` API, not keyboard hooks. Use **borderless windowed** mode so the raid card can show over the game. **Quest guide (`Ctrl+Shift+G`)**: an always-on-top popup for the current raid. Pick a step to see the wiki's guide for that quest (text and location screenshots), pictures of the items and keys involved, and a **Map** tab with extracts, locked doors and key spots, the raid's keys and quest places highlighted. Esc hides it, Up/Down change step. The same guide is in the Quests tab, and the Route tab's **Guide** button opens the popup. Pictures are downloaded once and cached in `data\cache`; the next raids are fetched in the background so the popup is instant in raid. Wiki content is CC BY-NC-SA, from escapefromtarkov.fandom.com.

With several monitors, pick which screen the game, the raid card and the main window use in **Settings** (or right-click the tray icon → *Move raid card to* / *Move main window to*). Window positions are remembered. No third-party tool is officially approved by BSG; this design avoids everything known to get people banned.

## Install and run
Pick any of these. Each sets up the Python environment the first time (needs Python 3.11–3.13 installed).

| Launcher | How |
|---|---|
| **`Tarkov Helper.bat`** | Double-click it. |
| **`tarkov-helper.ps1`** | Right-click → *Run with PowerShell*, or `.\tarkov-helper.ps1`. Options: `-Shortcut` puts a desktop shortcut on your desktop, `-Setup` reinstalls/updates, `-Console` runs attached to the console so you can see errors. |
| **`.venv\Scripts\tarkov-helper-gui.exe`** | The app as a windowed exe, created by the first setup. `-Shortcut` points the desktop shortcut here. |

Closing the window quits the app. Ctrl+C in a console also quits. To keep it running in the tray when you close the window instead, tick *Closing the window keeps the app running in the tray* in Settings. If the windowed app ever fails to start, the error is in `data\app.log`.

All data (`data\tarkov.db`, `data\settings.json`, cached wiki pictures) lives in the project's `data` folder, whichever way you start it.

### Command line
```powershell
.venv\Scripts\python -m tarkov_helper sync                      # quests, items, prices (tarkov.dev) + wiki tips
.venv\Scripts\python -m tarkov_helper route --level 12 --roubles 800000
.venv\Scripts\python -m tarkov_helper fir --missing
.venv\Scripts\python -m tarkov_helper shop --roubles 800000
.venv\Scripts\python -m tarkov_helper import-logs               # backfill progress from game logs
```

First run in the GUI:
1. Open **Profile** and set your level, roubles and trader loyalty levels.
2. Open **Settings** and check the log folder (it is auto-detected from the registry) and the wipe date.
3. Open the **Traders** screen in game (all trader portraits) and press **Ctrl+Shift+P**. The helper reads your level, roubles/dollars/euros, each trader's loyalty level and which traders are still locked, and shows them for you to confirm. It can also read a screenshot file or the clipboard (Profile tab). Quests you have accepted come from the game logs automatically.

## Data sources
- **Quests come from the [EFT Fandom wiki](https://escapefromtarkov.fandom.com/wiki/Escape_from_Tarkov_Wiki)** (CC BY-NC-SA).
  - The [Quests](https://escapefromtarkov.fandom.com/wiki/Quests) page is the list of current quests. Each quest page supplies its giver, loyalty-level gate, prerequisites, objectives, item/key/marker links and guide tips.
  - Kappa quests are the [Collector](https://escapefromtarkov.fandom.com/wiki/Collector) quest and every quest leading to it. Lightkeeper quests are worked out the same way.
  - Refreshed daily.
- **Prices, items and maps come from the [tarkov.dev API](https://tarkov.dev/api/)** (free, PvP `gameMode: regular`) when it's up.
  - It also gives each quest the game's own quest id, matched by name. Log auto-tracking needs those ids, so it only starts ticking quests after the first successful tarkov.dev sync.
  - To make tarkov.dev the quest source instead, set `"quest_source": "tarkov.dev"` in `data/settings.json`.
- Everything is cached in `data/tarkov.db` (SQLite), so the app works offline from the last sync.
- tarkov-market.com prices are optional and need your own paid API key (Settings). Their website is not scraped.

## Known limitations
- Found-in-raid hand-in quests show as "turn in once you have the items" until your Have counts (FIR tab or trader-screen OCR) cover them. For planning further ahead, the route assumes you collect them along the way.
- The wiki has no player-level requirements for most 1.x quests (they're gated by trader loyalty level), so level gates are estimated until tarkov.dev data is available.
- Trader loyalty levels aren't simulated forward, so quests behind a loyalty-level gate wait until you update Profile.
- Steps within a raid are grouped by zone name, not by an in-map path.
- OCR regions depend on your resolution and in-game UI scale; recalibrate if either changes.

## Development
```powershell
.venv\Scripts\python -m pytest
```
`tests/fixtures/snapshot.json` is a small synthetic dataset (real quest names, simplified objectives and prices). Regenerate it with `python tests/fixtures/make_snapshot.py`. See `AGENTS.md` for contributor rules.
