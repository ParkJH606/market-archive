@echo off
setlocal
cd /d C:\MarketArchive

echo [1/3] Run pdf_to_slides.py --once
.\.venv\Scripts\python.exe .\scripts\pdf_to_slides.py --once
if errorlevel 1 (
    echo [WARN] pdf_to_slides.py failed. Check logs\pdf_sync.log
)

echo [2/3] Run fetch_macro.py
if exist .\.venv\Scripts\python.exe (
    .\.venv\Scripts\python.exe .\scripts\fetch_macro.py
) else (
    echo [INFO] .venv not found. Falling back to python
    python .\scripts\fetch_macro.py
)
if errorlevel 1 (
    echo [WARN] fetch_macro.py failed. Check logs\macro_fetch.log
)

echo [3/3] Check git changes and commit/push
set "HAS_CHANGES="
for /f "delims=" %%i in ('git status --porcelain') do set "HAS_CHANGES=1"

if not defined HAS_CHANGES (
    echo [INFO] No changes to commit.
    exit /b 0
)

for /f "tokens=1-3 delims=-/ " %%a in ("%DATE%") do set "TODAY=%%a-%%b-%%c"
git add -A
git commit -m "daily: %TODAY% auto update"
if errorlevel 1 (
    echo [ERROR] git commit failed.
    exit /b 1
)

set "HAS_REMOTE="
for /f "delims=" %%r in ('git remote') do set "HAS_REMOTE=1"
if not defined HAS_REMOTE (
    echo [INFO] No git remote configured. Skipping pull/push.
    exit /b 0
)

git pull --rebase origin main
if errorlevel 1 (
    echo [ERROR] git pull --rebase origin main conflict. Aborting rebase.
    git rebase --abort >nul 2>&1
    if not exist logs mkdir logs
    echo %DATE% %TIME% [ERROR] git pull --rebase origin main conflict - aborted >> logs\daily_run.log
    exit /b 1
)

git push origin main
if errorlevel 1 (
    echo [ERROR] git push origin main failed.
    exit /b 1
)

echo [DONE] daily_run completed successfully.
exit /b 0
