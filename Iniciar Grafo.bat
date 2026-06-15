@echo off
title Grafo del Codigo
set "GDIR=C:\Users\SoporteAplicativo\Desktop\CERTIFICATON OFICIAL\graphify-out"
echo Sirviendo el grafo en http://localhost:8090/graph.html ...
start "Grafo del Codigo" /min python -m http.server 8090 -d "%GDIR%"
ping -n 3 127.0.0.1 >nul
if not "%1"=="nopause" start "" http://localhost:8090/graph.html
echo Listo.
