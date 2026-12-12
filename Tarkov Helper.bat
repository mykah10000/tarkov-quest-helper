@echo off
rem Starts Tarkov Quest Helper (sets it up on first run). Extra options: see tarkov-helper.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tarkov-helper.ps1" %*
if errorlevel 1 pause
