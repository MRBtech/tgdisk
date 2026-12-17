$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    python -m venv .venv
    & $py -m pip install -r requirements.txt pyinstaller
}

& $py -m unittest discover -s tests

New-Item -ItemType Directory -Force -Path "installer\staging\bin", "installer\staging\tools\passthrough" | Out-Null
& $py -m PyInstaller --noconfirm --onefile --console --name tgdisk --icon "$root\assets\tgdisk.ico" --distpath "$root\installer\staging\bin" --workpath "$root\build\cli" --specpath "$root\build" "$root\tgdisk_cli.py"
& $py -m PyInstaller --noconfirm --onefile --windowed --name TGDisk --icon "$root\assets\tgdisk.ico" --add-data "$root\assets;assets" --distpath "$root\dist" --workpath "$root\build\pyinstaller" --specpath "$root\build" "$root\tgdisk.pyw"

Copy-Item "dist\TGDisk.exe" "installer\staging\TGDisk.exe" -Force
Copy-Item "tools\passthrough\tgdisk-fs.exe", "tools\passthrough\winfsp-x64.dll" "installer\staging\tools\passthrough" -Force

$iscc = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { $iscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" }
& $iscc "installer\TGDisk.iss"
Write-Host "Installer built: installer\output\TGDisk-Setup.exe"
