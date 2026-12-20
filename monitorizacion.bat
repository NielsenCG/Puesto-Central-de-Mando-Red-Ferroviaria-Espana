@echo off
rem Arranca Prometheus y Grafana en Docker. La aplicacion se arranca con iniciar.bat.
rem
rem   monitorizacion.bat           los arranca
rem   monitorizacion.bat parar     los para, no se borran los datos
rem   monitorizacion.bat estado    dice si estan funcionando
setlocal EnableExtensions
chcp 65001 >nul
title Monitorizacion - Prometheus y Grafana
cd /d "%~dp0"
set "COMPOSE=docker compose -f docker-compose.monitoring.yml"

rem Los puertos se cogen de las variables de entorno, si no estan del .env y si no los de por defecto
if exist ".env" for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="GRAFANA_PORT" if not defined GRAFANA_PORT set "GRAFANA_PORT=%%B"
    if /i "%%A"=="PROMETHEUS_PORT" if not defined PROMETHEUS_PORT set "PROMETHEUS_PORT=%%B"
)
if not defined GRAFANA_PORT set "GRAFANA_PORT=3300"
if not defined PROMETHEUS_PORT set "PROMETHEUS_PORT=9390"
set "PANEL=http://localhost:%GRAFANA_PORT%/d/centro-control-ferroviario"

where docker >nul 2>nul
if errorlevel 1 (
    echo ERROR: Docker no esta instalado: https://www.docker.com/products/docker-desktop/
    goto :error
)
docker info >nul 2>nul
if errorlevel 1 (
    echo ERROR: Docker no esta en marcha. Abre Docker Desktop, espera a que arranque y repite.
    goto :error
)

if /i "%~1"=="parar" %COMPOSE% down & goto :eof
if /i "%~1"=="estado" %COMPOSE% ps & goto :eof

echo Arrancando Prometheus y Grafana (la primera vez descarga las imagenes) ...
%COMPOSE% up -d
if errorlevel 1 (
    echo ERROR: no se pudieron arrancar. Si un puerto esta ocupado, cambia GRAFANA_PORT o PROMETHEUS_PORT en .env.
    goto :error
)
echo.
echo     Grafana:     %PANEL%
echo     Prometheus:  http://localhost:%PROMETHEUS_PORT%/targets
echo     Detenerlos:  monitorizacion.bat parar
echo.
if not "%ABRIR_NAVEGADOR%"=="0" start "" "%PANEL%"
goto :eof

:error
echo.
pause
exit /b 1
