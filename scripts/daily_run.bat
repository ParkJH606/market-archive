@echo off
chcp 65001 >nul
setlocal
cd /d C:\MarketArchive

echo [1/3] PDF 슬라이드 변환 실행 (pdf_to_slides.py --once)
.\.venv\Scripts\python.exe scripts\pdf_to_slides.py --once
if errorlevel 1 (
    echo [경고] pdf_to_slides.py 실행 중 오류가 발생했습니다. logs\pdf_sync.log를 확인하세요.
)

echo [2/3] 매크로 지표 수집 실행 (fetch_macro.py)
.\.venv\Scripts\python.exe scripts\fetch_macro.py
if errorlevel 1 (
    echo [경고] fetch_macro.py 실행 중 오류가 발생했습니다. logs\macro_fetch.log를 확인하세요.
)

echo [3/3] Git 변경 사항 확인 및 커밋/푸시
set "HAS_CHANGES="
for /f "delims=" %%i in ('git status --porcelain') do set "HAS_CHANGES=1"

if not defined HAS_CHANGES (
    echo [정보] 변경 사항이 없어 커밋과 푸시를 건너뜁니다.
    exit /b 0
)

for /f "tokens=1-3 delims=-/ " %%a in ("%DATE%") do set "TODAY=%%a-%%b-%%c"
git add -A
git commit -m "daily: %TODAY% 자동 업데이트"
if errorlevel 1 (
    echo [오류] git commit에 실패했습니다.
    exit /b 1
)

set "HAS_REMOTE="
for /f "delims=" %%r in ('git remote') do set "HAS_REMOTE=1"
if not defined HAS_REMOTE (
    echo [안내] 등록된 Git 원격 저장소(remote)가 없어 git push를 건너뜁니다.
    exit /b 0
)

git push
if errorlevel 1 (
    echo [오류] git push에 실패했습니다.
    exit /b 1
)

echo [완료] 일일 자동화 작업이 정상 종료되었습니다.
exit /b 0
