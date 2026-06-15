@echo off
title Publicar en Internet (Cloudflare)
set "KEY=6969"
where cloudflared >nul 2>&1
if errorlevel 1 (
  echo ============================================================
  echo  cloudflared NO esta instalado.
  echo  Instalalo una sola vez con:
  echo.
  echo      winget install cloudflare.cloudflared
  echo.
  echo  Luego vuelve a ejecutar este archivo.
  echo ============================================================
  pause
  exit /b
)
call "%~dp0Detener Tokens.bat" >nul 2>&1
echo Iniciando servidor con CLAVE de acceso...
start "Centro Tokens (publico)" /min python "%~dp0token_tracker.py" 8099 127.0.0.1 %KEY%
ping -n 3 127.0.0.1 >nul
echo.
echo ============================================================
echo   CLAVE de acceso:  %KEY%
echo.
echo   Cuando abajo aparezca una URL  https://XXXX.trycloudflare.com
echo   abrela en el navegador agregando la clave al final:
echo.
echo       https://XXXX.trycloudflare.com/?key=%KEY%
echo ============================================================
echo   ADVERTENCIA: esto expone a INTERNET tus datos de tokens y el
echo   grafo del codigo. Comparte la URL + clave solo con quien confies.
echo   Cierra esta ventana para dejar de publicar.
echo.
cloudflared tunnel --url http://localhost:8099
