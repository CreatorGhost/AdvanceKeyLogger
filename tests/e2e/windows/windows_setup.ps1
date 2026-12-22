# Run in the Windows 11 ARM64 VM as Administrator (right-click -> Run with PowerShell).
# Installs Python 3.12 ARM64, prepares C:\akl, creates the venv and installs deps.
# Repo can be copied beforehand from the Mac to C:\akl (shared folder / zip).

$ErrorActionPreference = "Stop"
$PythonVersion = "3.12.10"
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-arm64.exe"
$RepoDir = "C:\akl"

Write-Host "==> Allow local scripts"
try { Set-ExecutionPolicy -Scope LocalMachine -ExecutionPolicy RemoteSigned -Force -ErrorAction Stop } catch { Write-Host "Execution policy unchanged (overridden): $($_.Exception.Message)" }

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "==> Downloading Python $PythonVersion (ARM64)"
    $installer = Join-Path $env:TEMP "python-arm64.exe"
    Invoke-WebRequest -Uri $PythonUrl -OutFile $installer
    Start-Process -FilePath $installer -ArgumentList "/quiet", "InstallAllUsers=1", "PrependPath=1", "Include_test=0" -Wait
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
}
python --version

if (-not (Test-Path $RepoDir)) {
    Write-Host "ERROR: copy the repo to $RepoDir first (zip from the Mac, extract here)."
    exit 1
}

Set-Location $RepoDir
Write-Host "==> Creating venv and installing dependencies"
if (-not (Test-Path "$RepoDir\venv")) { python -m venv venv }
& "$RepoDir\venv\Scripts\python.exe" -m pip install --upgrade pip
& "$RepoDir\venv\Scripts\python.exe" -m pip install -e ".[all]"
& "$RepoDir\venv\Scripts\python.exe" -m pip install pywin32

Write-Host "==> Checking imports"
& "$RepoDir\venv\Scripts\python.exe" -c "import pynput, PIL, cryptography, pyperclip, yaml, requests, psutil, jwt, fastapi, win32serviceutil; print('imports ok')"

Write-Host "==> Done. Next: seed_fixtures.ps1, then windows_smoke.ps1"
