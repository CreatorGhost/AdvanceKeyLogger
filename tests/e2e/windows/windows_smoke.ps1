# Minimal Windows smoke test for the agent. Run as the logged-in desktop user.
# Usage: powershell -ExecutionPolicy Bypass -File windows_smoke.ps1 -Config C:\akl\config.yaml
param(
    [string]$Config = "C:\akl\config.yaml",
    [string]$RepoDir = "C:\akl"
)

$ErrorActionPreference = "Stop"
$py = Join-Path $RepoDir "venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "venv python not found at $py" }

Write-Host "==> Starting agent (interactive desktop session) with $Config"
$log = Join-Path $env:TEMP "akl-agent.log"
$proc = Start-Process -FilePath $py -ArgumentList "main.py", "-c", $Config, "--log-level", "INFO" `
    -WorkingDirectory $RepoDir -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru
Start-Sleep -Seconds 8

Write-Host "==> Simulating keyboard input"
Add-Type -AssemblyName System.Windows.Forms
Start-Sleep -Seconds 2
[System.Windows.Forms.SendKeys]::SendWait("hello from windows smoke test")
Start-Sleep -Seconds 1
Set-Clipboard -Value "clipboard-smoke-value"
Start-Sleep -Seconds 6

Write-Host "==> Agent PID $($proc.Id); log: $log"
if ($proc.HasExited) { Write-Host "WARNING: agent exited early with code $($proc.ExitCode)" }
Get-Content $log -Tail 30
Write-Host "==> Stop the agent with Ctrl+C or from the dashboard (shutdown / self_destruct)"
