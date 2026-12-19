param([string]$Python = "python")

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $here
try {
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name "GTA6-PS5-PC-Converter" `
        --icon "assets\app.ico" `
        --add-data "assets\app.ico;assets" `
        --collect-all cryptography `
        --distpath "dist" --workpath "build" --specpath "." "app.py"
} finally {
    Pop-Location
}
