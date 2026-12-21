@echo off
rem Aklima demo (issue #49): fresh database, shared timetable, server + frontend + simulator.
rem Details: docs\demo.md
chcp 65001 >nul
cd /d "%~dp0backend"

rem Fixed demo secret (#114): the server and the simulator derive every room's device key from it.
set AKLIMA_DEVICE_SECRET=aklima-demo-secret

rem Fixed demo login secret (#130): without it the server refuses to start at all.
set AKLIMA_SECRET=aklima-demo-login-secret

echo [1/3] Building a fresh database: the real rooms, with the planned contactors and current meters...
python -m db.seed --planned-hardware || goto :error

echo [2/3] Writing the server timetable for the simulator...
python -m demo_schedule --out demo_schedule.json --full-day 109,110,111,114,116 || goto :error

echo [3/3] Starting the server, the frontend and the simulator...
start "Aklima server" cmd /k "cd /d "%~dp0backend" && uvicorn main:app"
start "Aklima frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev"
timeout /t 5 >nul
start "Aklima simulator" cmd /k "cd /d "%~dp0" && python hardware\simulator\simulator.py --planned-hardware --schedule backend\demo_schedule.json --start 07:30 --speed 30 --outside-min 26 --outside-max 34 --quiet --at "08:30 fault cooling 111-A" --at "09:00 fault sensor 116 presence" --at "10:00 remote 109-A off" --at "10:00 remote 109-B off" --at "10:45 leave 114" --at "11:20 back 114" --at "11:30 clear 111-A" --at "21:15 remote 117-A on""

echo.
echo Open http://localhost:5173  (password 1234 for every user)
echo In the simulator window: pause / resume / speed 5
goto :eof

:error
echo.
echo Something failed. Read the message above.
pause
