@echo off
rem Exporta los chats de Chatwoot a archivos Markdown (uno por dia) para auditarlos con una IA externa.
rem Doble clic para usarlo. Si se corta, vuelve a abrirlo con las mismas fechas: sigue donde quedo.
setlocal
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

set "PY=py -3"
where py >nul 2>nul <nul || set "PY=python"
%PY% -c "import requests, dotenv" >nul 2>nul <nul
if errorlevel 1 (
  echo No se encontro Python con los paquetes del proyecto. Instala con:  py -3 -m pip install -r requirements.txt
  pause
  exit /b 1
)
if not exist ".env" (
  echo Falta el archivo .env con los datos de Chatwoot en %CD%
  pause
  exit /b 1
)

echo.
echo === Exportar chats de Chatwoot ===
echo Deja en blanco para usar el valor entre corchetes.
echo.
set "DESDE="
set /p "DESDE=Fecha inicial AAAA-MM-DD [2026-08-03]: "
if "%DESDE%"=="" set "DESDE=2026-08-03"
set "HASTA="
set /p "HASTA=Fecha final AAAA-MM-DD [hoy]: "
set "SALIDA="
set /p "SALIDA=Carpeta de salida [%CD%\exportacion_chats]: "
if "%SALIDA%"=="" set "SALIDA=%CD%\exportacion_chats"

set "ARGS=--desde %DESDE% --salida "%SALIDA%""
if not "%HASTA%"=="" set "ARGS=%ARGS% --hasta %HASTA%"

echo.
chcp 65001 >nul
echo Exportando a: %SALIDA%
echo (Puedes cerrar esta ventana cuando quieras; al volver a abrirlo sigue desde los dias que falten.)
echo.
%PY% -u scripts\exportar_chats.py %ARGS%

echo.
if exist "%SALIDA%" start "" explorer "%SALIDA%"
pause
