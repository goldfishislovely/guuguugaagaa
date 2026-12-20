@echo off
setlocal
set "ROOT=%~dp0"
set "FREEFALL_DATA_DIR=%ROOT%.freefall-data"
set "PIP_CACHE_DIR=%ROOT%.cache\pip"
set "HF_HOME=%ROOT%.cache\huggingface"
set "TEMP=%ROOT%.cache\tmp"
set "TMP=%ROOT%.cache\tmp"
if not exist "%FREEFALL_DATA_DIR%" mkdir "%FREEFALL_DATA_DIR%"
if not exist "%HF_HOME%" mkdir "%HF_HOME%"
start "" "%ROOT%.venv\Scripts\pythonw.exe" -m freefall.windows_app %*
