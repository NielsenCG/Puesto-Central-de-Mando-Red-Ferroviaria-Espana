@echo off
rem Arranca la aplicacion. Si falta el .venv, las dependencias o el .env los crea.
rem
rem   iniciar.bat            usa datos reales y si las APIs fallan el simulador
rem   iniciar.bat demo       usa el simulador, no hace falta internet ni clave
rem   iniciar.bat instalar   borra el .venv, lo vuelve a crear y arranca
rem   iniciar.bat preparar   lo instala todo pero no arranca
rem
rem Se puede cambiar el puerto con PORT y no abrir el navegador con ABRIR_NAVEGADOR=0
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Centro de Control Ferroviario IA
cd /d "%~dp0" || goto :error

rem Borramos estas variables porque las de otra instalacion (conda) pueden dar fallos
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"

rem Windows no deja usar rutas de mas de 260 caracteres y la libreria de Claude tiene nombres
rem muy largos. Si la carpeta del proyecto pasa de 80 el entorno se crea en una mas corta
set "ENTORNO=.venv"
if not "%CD:~80,1%"=="" if defined LOCALAPPDATA set "ENTORNO=%LOCALAPPDATA%\Trenes_venv"
set "PYTHON=%ENTORNO%\Scripts\python.exe"
set "INSTALADO=%ENTORNO%\.requirements_instalados.txt"
if not defined PORT set "PORT=8000"

for %%F in (requirements.txt app\__main__.py app\main.py frontend\index.html knowledge_base) do if not exist "%%F" (
    echo ERROR: falta "%%F". Vuelve a descargar el proyecto de GitHub.
    goto :error
)

rem 1. Entorno virtual
if /i "%~1"=="instalar" goto :borrar
if not exist "%ENTORNO%" goto :crear
call :probar "%PYTHON%" && goto :dependencias
echo El entorno virtual no funciona: el Python con el que se creo ya no esta. Se rehace.

:borrar
if exist "%ENTORNO%" rmdir /s /q "%ENTORNO%"
if exist "%ENTORNO%" (
    echo ERROR: no se pudo borrar "%ENTORNO%". Cierra los programas que lo usen y repite.
    goto :error
)

:crear
set "PY_CMD="
call :buscar_python
if not defined PY_CMD call :instalar_python
if not defined PY_CMD (
    echo ERROR: no hay Python 3.11 o superior. Instalalo desde https://www.python.org/downloads/
    echo marcando "Add python.exe to PATH" y repite.
    goto :error
)
echo [1/3] Creando "%ENTORNO%" con %PY_CMD% ...
%PY_CMD% -m venv "%ENTORNO%" || goto :error

rem 2. Dependencias, se instalan si cambia requirements.txt o falta alguna
:dependencias
fc /b requirements.txt "%INSTALADO%" >nul 2>nul && call :comprobar && goto :configuracion
echo [2/3] Instalando dependencias, puede tardar unos minutos ...
"%PYTHON%" -m pip --version >nul 2>nul || "%PYTHON%" -m ensurepip --upgrade >nul
"%PYTHON%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
    echo ERROR: no se pudieron instalar, el motivo sale justo encima. Revisa la conexion a internet y repite.
    goto :error
)
rem Si a un paquete le faltan archivos pip no se da cuenta, por eso se reinstala todo
call :comprobar || "%PYTHON%" -m pip install --disable-pip-version-check -q --force-reinstall -r requirements.txt
call :comprobar
if errorlevel 1 (
    echo ERROR: las dependencias no han quedado bien. Ejecuta: iniciar.bat instalar
    goto :error
)
copy /y requirements.txt "%INSTALADO%" >nul

:configuracion
if not exist "data" mkdir "data"
if not exist ".env" if exist ".env.example" (
    copy /y ".env.example" ".env" >nul
    echo Creado .env. La clave de Claude es opcional: ANTHROPIC_API_KEY.
)
if /i "%~1"=="preparar" (
    echo Todo listo. Arranca con:  iniciar.bat
    exit /b 0
)

rem 3. Arranque
set "OPCIONES=--port %PORT%"
if /i "%~1"=="demo" set "OPCIONES=%OPCIONES% --demo"
if not "%ABRIR_NAVEGADOR%"=="0" set "OPCIONES=%OPCIONES% --open"
echo [3/3] Arrancando ... Para detener el servidor pulsa Ctrl+C
"%PYTHON%" -m app %OPCIONES% || goto :error
exit /b 0


rem Funciones

:probar
rem Comprueba que ese Python funciona y es 3.11 o superior
%* -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && exit /b 0
exit /b 1

:comprobar
"%PYTHON%" -c "import fastapi, uvicorn, httpx, pydantic_settings, prometheus_client, numpy, anthropic" >nul 2>nul && exit /b 0
exit /b 1

:buscar_python
for %%V in (3.13 3.12 3.11 3) do call :candidato py -%%V
for %%C in (python python3) do call :candidato %%C
rem Si se acaba de instalar todavia no esta en el PATH, lo buscamos en su carpeta
for %%V in (313 312 311 314) do (
    call :candidato "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
    call :candidato "%ProgramFiles%\Python%%V\python.exe"
)
exit /b 0

:candidato
if not defined PY_CMD call :probar %* && set PY_CMD=%*
exit /b 0

:instalar_python
where winget >nul 2>nul || exit /b 1
choice /c SN /m "No hay Python 3.11 o superior. Instalar Python 3.13 con winget, solo para tu usuario"
if errorlevel 2 exit /b 1
winget install --id Python.Python.3.13 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
call :buscar_python
exit /b 0

:error
echo.
pause
exit /b 1
