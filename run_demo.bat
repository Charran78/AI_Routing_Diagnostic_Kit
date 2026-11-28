@echo off
setlocal
set "SCRIPT_DIR=%~dp0"

echo ============================================================
echo   AI Routing Diagnostic Kit (v0.1) - Demo Gatekeeper Local
echo ============================================================

if not exist "%SCRIPT_DIR%02_clasificador\.env" (
    if not exist "%SCRIPT_DIR%.env.example" (
        echo [ERROR] No se encuentra "%SCRIPT_DIR%.env.example"
        exit /b 1
    )
    copy /Y "%SCRIPT_DIR%.env.example" "%SCRIPT_DIR%02_clasificador\.env" >nul
    if errorlevel 1 exit /b 1
    echo [INFO] Creado 02_clasificador\.env desde .env.example
)

echo.
echo [1/2] Ejecutando clasificador Gatekeeper sobre golden_set.jsonl...
python "%SCRIPT_DIR%02_clasificador\email_classifier.py" --golden
if errorlevel 1 exit /b %ERRORLEVEL%

echo.
echo [2/2] Ejecutando harness de auditoria (Calidad, PII, Seguridad y Coste)...
python "%SCRIPT_DIR%01_harness\eval_harness.py"
if errorlevel 1 exit /b %ERRORLEVEL%

echo.
echo Demo completada. Resultados guardados en %SCRIPT_DIR%02_clasificador\results.jsonl
