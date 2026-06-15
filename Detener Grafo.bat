@echo off
echo Deteniendo el servidor del grafo (puerto 8090)...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8090" ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
echo Detenido.
timeout /t 1 >nul
