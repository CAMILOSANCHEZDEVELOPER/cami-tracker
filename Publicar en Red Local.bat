@echo off
title Publicar en Red Local (WiFi)
call "%~dp0Detener Tokens.bat" >nul 2>&1
set "IP="
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do if not defined IP set "IP=%%a"
set "IP=%IP: =%"
echo Sirviendo el Centro de Tokens+Graphify en toda la red local...
start "Centro Tokens (red)" /min python "%~dp0token_tracker.py" 8099 0.0.0.0
ping -n 3 127.0.0.1 >nul
echo.
echo   En este PC:        http://localhost:8099
echo   En otros equipos:  http://%IP%:8099
echo   (deben estar en la misma red / WiFi)
echo.
echo   ADVERTENCIA: cualquiera en tu red local podra ver tus datos de tokens
echo   y el grafo del codigo. Usalo solo en redes de confianza.
echo.
pause
