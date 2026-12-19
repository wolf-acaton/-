@echo off
rem Aklima demo (issue #49): fresh database, shared timetable, server + frontend + simulator.
rem Details: docs\demo.md
chcp 65001 >nul
cd /d "%~dp0backend"

echo [1/3] Building a fresh database (demo building, 38 rooms) with today's lessons...
python -m db.seed --demo || goto :error

echo [2/3] Writing the server timetable for the simulator...
python -m demo_schedule --out demo_schedule.json || goto :error

echo [3/3] Starting the server, the frontend and the simulator...
start "Aklima server" cmd /k "cd /d "%~dp0backend" && uvicorn main:app"
start "Aklima frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev"
timeout /t 5 >nul
start "Aklima simulator" cmd /k "cd /d "%~dp0" && python hardware\simulator\simulator.py --demo --schedule backend\demo_schedule.json --start 07:30 --speed 30 --outside-min 26 --outside-max 34 --quiet --at "08:30 fault cooling 105-A" --at "09:00 fault sensor 106 presence" --at "10:00 remote 103-A off" --at "10:00 remote 103-B off" --at "10:45 leave 102" --at "11:20 back 102" --at "11:30 clear 105-A" --at "21:15 remote 110-A on""

echo.
echo Open http://localhost:5173  (password 1234 for every user)
echo In the simulator window: pause / resume / speed 5
goto :eof

:error
echo.
echo Something failed. Read the message above.
pause
