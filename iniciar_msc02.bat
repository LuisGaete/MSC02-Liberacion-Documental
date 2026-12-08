@echo off
setlocal
title MSC-02 - Liberacion documental
cd /d "%~dp0"

echo ==============================================================
echo  MSC-02 - Gestion de liberacion documental
echo  Carpeta: %CD%
echo ==============================================================
echo.

rem --- Buscar Python: primero "py" (lanzador oficial), luego "python" ---
set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto :python_ok
python --version >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto :python_ok
goto :sin_python

:python_ok
echo Python encontrado:
%PY% --version
echo.

if exist ".venv\Scripts\python.exe" goto :venv_ok
echo [1/4] Creando el entorno virtual, solo la primera vez...
%PY% -m venv .venv
if errorlevel 1 goto :error_venv

:venv_ok
set "VPY=.venv\Scripts\python.exe"

echo [2/4] Instalando dependencias, la primera vez tarda 1 a 3 minutos...
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto :error_pip

echo.
echo [3/4] Preparando la base de datos...
"%VPY%" manage.py migrate
if errorlevel 1 goto :error_migrate
if exist "datos_demo\clientes_demo.xlsx" goto :demo_ok
"%VPY%" manage.py cargar_demo
if errorlevel 1 goto :error_demo

:demo_ok
echo.
echo [4/4] Iniciando el servidor en http://127.0.0.1:8000
echo Usuarios de demo: doc.ana, vent.carla, vent.pedro, cons.diego, fin.elena
echo Contrasena de todos: msc02demo
echo Para detener el sistema, cierre esta ventana o presione Ctrl+C.
echo.
start "" "http://127.0.0.1:8000"
"%VPY%" manage.py runserver
echo.
echo El servidor se detuvo.
pause
exit /b 0

:sin_python
echo [ERROR] No se encontro Python en este computador.
echo Instale Python 3.12 o superior desde https://www.python.org/downloads/
echo y en la primera pantalla del instalador marque "Add python.exe to PATH".
echo Luego vuelva a abrir este archivo.
goto :fin_error

:error_venv
echo [ERROR] No se pudo crear el entorno virtual en "%CD%\.venv".
echo Pruebe descomprimiendo el ZIP en una carpeta simple, por ejemplo C:\MSC02
goto :fin_error

:error_pip
echo [ERROR] Fallo la instalacion de dependencias.
echo Revise su conexion a internet y vuelva a abrir este archivo.
goto :fin_error

:error_migrate
echo [ERROR] Fallo la preparacion de la base de datos.
goto :fin_error

:error_demo
echo [ERROR] Fallo la carga de datos de demo.
goto :fin_error

:fin_error
echo.
echo Si el problema sigue, envie una captura de esta ventana.
pause
exit /b 1
