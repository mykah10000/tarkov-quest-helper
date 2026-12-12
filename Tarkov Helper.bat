@echo off
rem Starts Tarkov Quest Helper without keeping a console window open.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m tarkov_helper gui
