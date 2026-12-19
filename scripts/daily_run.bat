@echo off
setlocal
cd /d C:\MarketArchive

set "HAS_REMOTE="
for /f "delims=" %%r in ('git remote') do set "HAS_REMOTE=1"

echo [1/4] Sync latest remote changes before run
if defined HAS_REMOTE (
    git pull --rebase -X ours origin main
    if errorlevel 1 (
        echo [ERROR] Pre-run git pull --rebase -X ours origin main failed. Aborting rebase.
        git rebase --abort >nul 2>&1
        if not exist logs mkdir logs
        echo %DATE% %TIME% [ERROR] Pre-run git pull --rebase -X ours origin main failed - aborted >> logs\daily_run.log
        exit /b 1
    )
) else (
    echo [INFO] No git remote configured. Skipping pre-run pull.
)

echo [2/4] Run pdf_to_slides.py --once
.\.venv\Scripts\python.exe .\scripts\pdf_to_slides.py --once
if errorlevel 1 (
    echo [WARN] pdf_to_slides.py failed. Check logs\pdf_sync.log
)

echo [3/4] Run fetch_macro.py
if exist .\.venv\Scripts\python.exe (
    .\.venv\Scripts\python.exe .\scripts\fetch_macro.py
) else (
    echo [INFO] .venv not found. Falling back to python
    python .\scripts\fetch_macro.py
)
if errorlevel 1 (
    echo [WARN] fetch_macro.py failed. Check logs\macro_fetch.log
)

echo [4/4] Check git changes and commit/pull/push
set "HAS_CHANGES="
for /f "delims=" %%i in ('git status --porcelain') do set "HAS_CHANGES=1"

if not defined HAS_CHANGES (
    echo [INFO] No changes to commit.
    exit /b 0
)

git add -A
git commit -m "chore: daily auto update"
if errorlevel 1 (
    echo [ERROR] git commit failed.
    exit /b 1
)

if not defined HAS_REMOTE (
    echo [INFO] No git remote configured. Skipping pull/push.
    exit /b 0
)

git pull --rebase -X ours origin main
if errorlevel 1 (
    echo [ERROR] Pre-push git pull --rebase -X ours origin main failed. Aborting rebase.
    git rebase --abort >nul 2>&1
    if not exist logs mkdir logs
    echo %DATE% %TIME% [ERROR] Pre-push git pull --rebase -X ours origin main failed - aborted >> logs\daily_run.log
    exit /b 1
)

git push origin main
if errorlevel 1 (
    echo [ERROR] git push origin main failed.
    exit /b 1
)

echo [DONE] daily_run completed successfully.
exit /b 0
