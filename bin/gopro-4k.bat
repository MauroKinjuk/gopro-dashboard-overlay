@echo off
REM Script para generar overlay de ciclismo en 4K (3840x2160)
REM Uso: gopro-4k.bat <ruta_al_gpx> [nombre_salida] [duracion_segundos]

REM Detectar directorio del proyecto (directorio padre de donde está este script)
for %%I in ("%~dp0..") do set "PROJECT_DIR=%%~fI"

if "%~1"=="" (
    echo Error: Debes especificar la ruta al archivo GPX
    echo Uso: gopro-4k.bat "ruta\a\tu_archivo.gpx" [nombre_salida] [duracion_segundos]
    exit /b 1
)

set "GPX_FILE=%~1"

if "%~2"=="" (
    for %%F in ("%GPX_FILE%") do set "OUTPUT_NAME=%%~nF-dashboard.mov"
) else (
    set "OUTPUT_NAME=%~2"
)

set "DURATION_ARG="
if not "%~3"=="" set "DURATION_ARG=--duration %~3"

REM Segmentos de render en paralelo (cada uno con su ffmpeg). 1 = desactivado
if "%JOBS%"=="" set "JOBS=3"

echo Generando overlay 4K para: %GPX_FILE%
echo Salida: %OUTPUT_NAME%
echo Segmentos en paralelo: %JOBS%

python "%PROJECT_DIR%\bin\gopro-dashboard.py" ^
  --font "%PROJECT_DIR%\fonts\BarlowCondensed-ExtraBoldItalic.ttf" ^
  --use-gpx-only ^
  --gpx "%GPX_FILE%" ^
  --profile overlay-capcut ^
  --overlay-size 3840x2160 ^
  "%OUTPUT_NAME%" ^
  --units-speed kph ^
  --jobs %JOBS% ^
  --exclude temperature,moving_map ^
  --layout-xml "%PROJECT_DIR%\gopro_overlay\layouts\Bici_4k_Propuesta_3840x2160.xml" %DURATION_ARG%
