# One-time setup: Windows Task Scheduler — every Wednesday 12:00, open this project in Cursor.
# Run from an elevated or normal PowerShell:
#   powershell -ExecutionPolicy Bypass -File .cursor/hooks/register-weekly-task.ps1

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$taskName = "Orchestra-WeeklyReview-Wed12"

$cursorCmd = $null
foreach ($c in @(
        "$env:LOCALAPPDATA\Programs\cursor\Cursor.exe",
        "$env:LOCALAPPDATA\Programs\Cursor\Cursor.exe"
    )) {
    if (Test-Path $c) {
        $cursorCmd = $c
        break
    }
}

if (-not $cursorCmd) {
    $fromPath = Get-Command cursor -ErrorAction SilentlyContinue
    if ($fromPath) {
        $cursorCmd = $fromPath.Source
    }
}

if (-not $cursorCmd) {
    Write-Error "Cursor executable not found. Install Cursor or add it to PATH, then re-run."
}

$action = New-ScheduledTaskAction -Execute $cursorCmd -Argument "`"$repoRoot`""
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Wednesday -At "12:00"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "Registered scheduled task '$taskName'."
Write-Host "Every Wednesday at 12:00 Cursor opens: $repoRoot"
Write-Host "Then start a new Agent chat; sessionStart hook runs review-bugbot and review-security if git has changes."
