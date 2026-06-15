@echo off
title Reconstruir Grafo
echo Reconstruyendo el grafo del codigo (solo carpeta src/)...
echo Esto usa graphify (debe estar instalado: uv tool install graphifyy).
cd /d "C:\Users\SoporteAplicativo\Desktop\CERTIFICATON OFICIAL"
graphify extract . --force
echo.
echo Listo. Ahora ejecuta "Reiniciar Grafo.bat" y refresca el navegador.
pause
