@echo off
echo Deteniendo Monitor de Tokens (puerto 8099)...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8099" ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
echo Detenido.
timeout /t 1 >nul
