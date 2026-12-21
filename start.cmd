@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3.11 -c "import sys" >nul 2>nul
if errorlevel 1 goto try312
py -3.11 start.py %*
goto finish
:try312
py -3.12 -c "import sys" >nul 2>nul
if errorlevel 1 goto fallback
py -3.12 start.py %*
goto finish
:fallback
python start.py %*
:finish
if errorlevel 1 pause