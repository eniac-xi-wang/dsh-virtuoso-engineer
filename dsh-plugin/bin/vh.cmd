@echo off
setlocal enabledelayedexpansion

set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "PLUGIN_DIR=%%~fI"
for %%I in ("%PLUGIN_DIR%\..") do set "REPO_DIR=%%~fI"

set "PY_BIN="
if defined VH_PYTHON (
  if exist "%VH_PYTHON%" set "PY_BIN=%VH_PYTHON%"
)
if not defined PY_BIN (
  if exist "%REPO_DIR%\.venv\Scripts\python.exe" set "PY_BIN=%REPO_DIR%\.venv\Scripts\python.exe"
)
if not defined PY_BIN (
  where python3 >nul 2>&1 && for /f "delims=" %%P in ('where python3 2^>nul') do if not defined PY_BIN set "PY_BIN=%%P"
)
if not defined PY_BIN (
  where python >nul 2>&1 && for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY_BIN set "PY_BIN=%%P"
)

if exist "%PLUGIN_DIR%\runtime\virtuoso_harness" (
  if defined PYTHONPATH (
    set "PYTHONPATH=%PLUGIN_DIR%\runtime;%PYTHONPATH%"
  ) else (
    set "PYTHONPATH=%PLUGIN_DIR%\runtime"
  )
)

if defined PY_BIN (
  "%PY_BIN%" -m virtuoso_harness %*
  exit /b %ERRORLEVEL%
)

where py >nul 2>&1
if %ERRORLEVEL%==0 (
  py -3 -m virtuoso_harness %*
  exit /b %ERRORLEVEL%
)

echo {"ok":false,"data":null,"error":{"code":"E_CONN","message":"Python 3.11+ not found for bundled vh client"},"meta":{"cmd":"vh","elapsed_ms":0,"workspace":null,"recorded":false}}
exit /b 2
