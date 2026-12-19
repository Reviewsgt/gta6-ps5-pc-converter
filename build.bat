@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "GTA6-PS5-PC-Converter" ^
  --icon "assets\app.ico" ^
  --add-data "assets\app.ico;assets" ^
  --collect-all cryptography ^
  --distpath "dist" --workpath "build" --specpath "." "app.py"
if errorlevel 1 pause
