@echo off
title CampusAI Development Server ^& Auto-Login
echo ========================================================================
echo   CAMPUS AI - STARTING LOCAL DEVELOPMENT WITH AUTO-LOGIN
echo ========================================================================
echo.
echo Starting PostgreSQL, Redis, Backend API, and Worker via Docker Compose...
echo   [Backend API]:  http://localhost:8000
echo   [Backend Docs]: http://localhost:8000/docs
echo   [User Portal]:  http://localhost:3000/login?autologin=true
echo   [Admin Portal]: http://localhost:3001/login?autologin=superadmin
echo.
echo Keep this command prompt window open while testing the application.
echo Press Ctrl+C to stop all services.
echo ========================================================================
echo.
node scripts/start-dev-with-redis.js --open
pause
