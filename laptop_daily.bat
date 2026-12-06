@echo off
rem Daily laptop job search (Windows Task Scheduler runs this at 7:30 PM).
rem Full search + Claude scoring, then the best jobs go to Telegram as an L-numbered list.
cd /d "%~dp0"
if not exist output\logs mkdir output\logs
echo ==== %date% %time% start ==== >> output\logs\laptop_daily.log
"C:\Program Files\Python310\python.exe" run.py daily --no-open >> output\logs\laptop_daily.log 2>&1
echo ==== %date% %time% end (exit %errorlevel%) ==== >> output\logs\laptop_daily.log
