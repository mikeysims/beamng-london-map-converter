@echo off
rem Getaway London map builder. Needs Python 3 (python.org) and Blender 4.2+.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw tools\gw_builder.py) || (python tools\gw_builder.py || (echo Python not found. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^). & pause))
