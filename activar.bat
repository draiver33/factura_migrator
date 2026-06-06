@echo off
echo ================================================
echo     MIGRACIÓN DE DOCUMENTOS DE VENTA PSKLOUD A ADAPTAPRO
echo ================================================

cd /d C:\Users\draiv\factura_migrator

:: Activar el entorno virtual
call .\venv\Scripts\activate.bat

:: Forzar el PATH correcto
set PATH=C:\Users\draiv\factura_migrator\venv\Scripts;%PATH%

echo ✅ Entorno virtual activado correctamente.
echo.

:: Verificar que las librerías estén instaladas
python -c "import sqlalchemy, pandas, rich; print('✅ Librerías OK')"

echo.
echo Para ejecutar el migrador escribe:
echo python -m src.extractors.facturas
echo.

cmd /k