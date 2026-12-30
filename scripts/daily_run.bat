@echo off
setlocal
if defined MA_WORKDIR (
    cd /d "%MA_WORKDIR%"
) else (
    cd /d C:\MarketArchive
)

set "HAS_REMOTE="
for /f "delims=" %%r in ('git remote') do set "HAS_REMOTE=1"

echo [1/4] Sync latest remote changes before run
if defined HAS_REMOTE (
    if not exist logs mkdir logs
    git pull --rebase --autostash origin main > logs\_git_pull_pre.tmp 2>&1
    if errorlevel 1 (
        echo [ERROR] Pre-run git pull --rebase --autostash origin main failed. Aborting rebase.
        type logs\_git_pull_pre.tmp
        echo [%DATE% %TIME%] [ERROR] Pre-run git pull --rebase --autostash origin main failed >> logs\daily_run.log
        type logs\_git_pull_pre.tmp >> logs\daily_run.log
        del /q logs\_git_pull_pre.tmp >nul 2>&1
        git rebase --abort >> logs\daily_run.log 2>&1
        exit /b 1
    )
    type logs\_git_pull_pre.tmp
    del /q logs\_git_pull_pre.tmp >nul 2>&1
) else (
    echo [INFO] No git remote configured. Skipping pre-run pull.
)

echo [2/4] Run pdf_to_slides.py --once (slides only)
if exist .\.venv\Scripts\python.exe (
    .\.venv\Scripts\python.exe .\scripts\pdf_to_slides.py --once
) else (
    python .\scripts\pdf_to_slides.py --once
)
if errorlevel 1 (
    echo [WARN] pdf_to_slides.py failed. Check logs\pdf_sync.log
    if not exist logs mkdir logs
    echo [%DATE% %TIME%] [WARN] pdf_to_slides.py failed >> logs\daily_run.log
)

echo [3/4] Stage slide outputs only (archive/, data/slides_manifest.json)
if exist archive git add -- archive/
if exist data\slides_manifest.json git add -- data\slides_manifest.json

set "FORBIDDEN_STAGED="
for /f "delims=" %%f in ('git diff --cached --name-only') do (
    echo %%f| findstr /i /r "^logs/ \.gsheet$ ^data/macro_history\.json$ ^data/macro_10y\.csv ^\.env service_account credentials" >nul && set "FORBIDDEN_STAGED=1"
)
if defined FORBIDDEN_STAGED (
    echo [ERROR] Forbidden file detected in staged changes. Aborting commit.
    git reset >nul 2>&1
    exit /b 1
)

set "HAS_STAGED="
for /f "delims=" %%i in ('git diff --cached --name-only') do set "HAS_STAGED=1"
if defined HAS_STAGED (
    git commit -m "chore: daily slide update"
    if errorlevel 1 (
        echo [ERROR] git commit failed.
        exit /b 1
    )
) else (
    echo [INFO] No slide changes to commit.
)

echo [4/4] Push local commits (including ahead commits)
if not defined HAS_REMOTE (
    echo [INFO] No git remote configured. Skipping pull/push.
    exit /b 0
)

set "AHEAD_COUNT=0"
for /f "delims=" %%c in ('git rev-list --count origin/main..HEAD 2^>nul') do set "AHEAD_COUNT=%%c"
if "%AHEAD_COUNT%"=="0" (
    echo [INFO] No local commits to push.
    exit /b 0
)

if not exist logs mkdir logs
git pull --rebase --autostash origin main > logs\_git_pull_post.tmp 2>&1
if errorlevel 1 (
    echo [ERROR] Pre-push git pull --rebase --autostash origin main failed. Aborting rebase.
    type logs\_git_pull_post.tmp
    echo [%DATE% %TIME%] [ERROR] Pre-push git pull --rebase --autostash origin main failed >> logs\daily_run.log
    type logs\_git_pull_post.tmp >> logs\daily_run.log
    del /q logs\_git_pull_post.tmp >nul 2>&1
    git rebase --abort >> logs\daily_run.log 2>&1
    exit /b 1
)
type logs\_git_pull_post.tmp
del /q logs\_git_pull_post.tmp >nul 2>&1

git push origin main
if errorlevel 1 (
    echo [ERROR] git push origin main failed.
    exit /b 1
)

echo [DONE] daily_run completed successfully.
exit /b 0
