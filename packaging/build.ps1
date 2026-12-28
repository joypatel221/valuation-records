# Build the program and its setup wizard.  Run from the project folder:  .\packaging\build.ps1
# PyInstaller writes its progress to stderr, which Windows PowerShell 5.1 would treat as an error,
# so each step is checked by its exit code instead.
$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Step($what, [scriptblock]$run) {
    Write-Host "== $what"
    & $run 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $what"; exit 1 }
}

# A fresh computer: make the Python environment the build needs.
if (-not (Test-Path .venv\Scripts\python.exe)) {
    Step "Python environment" { py -3 -m venv .venv }
    Step "Libraries" { .venv\Scripts\python.exe -m pip install -q -r requirements.txt -r requirements-dev.txt pyinstaller }
}
$version = (.venv\Scripts\python.exe -c "from app.version import VERSION; print(VERSION)").Trim()
Write-Host "== Version $version"

# Old output is removed first; antivirus scanning can hold it for a moment, so try a few times.
foreach ($old in "build", "dist") {
    for ($i = 0; $i -lt 5 -and (Test-Path $old); $i++) {
        Remove-Item -Recurse -Force $old -ErrorAction SilentlyContinue
        if (Test-Path $old) { Start-Sleep -Seconds 2 }
    }
    if (Test-Path $old) { Write-Host "FAILED: could not remove the old $old folder (close the program if it is open)"; exit 1 }
}

Step "Update signing key" { .venv\Scripts\python.exe packaging\make_update.py key }
Step "Icon and wizard pictures" { .venv\Scripts\python.exe packaging\make_icon.py }
Step "Program (PyInstaller)" { .venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\valuation.spec }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Write-Host "The program is built in dist\Valuation Records. To make the setup wizard, install Inno Setup 6:"
    Write-Host "    winget install --id JRSoftware.InnoSetup --scope user"
    Write-Host "and run this again."
    exit 0
}
Step "Setup wizard (Inno Setup)" { & $iscc /Q "/DAppVersion=$version" packaging\installer.iss }
Step "Update file" { .venv\Scripts\python.exe packaging\make_update.py pack }
Write-Host ""
Write-Host "First install on a computer:  dist\Valuation Records Setup.exe"
Write-Host "Update an installed copy:     dist\Valuation Records $version.vrupdate  (pen drive, shared folder or WhatsApp)"
