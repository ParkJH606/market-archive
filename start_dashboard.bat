@echo off
cd /d C:\MarketArchive
echo MarketArchive Dashboard: http://localhost:8000/dashboard/current/
start http://localhost:8000/dashboard/current/
.\.venv\Scripts\python.exe -m http.server 8000
