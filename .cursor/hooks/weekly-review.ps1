# Weekly Wednesday noon review gate for Cursor sessionStart.
# If Wed >= 12:00 local, not yet run this ISO week, and git has changes since last review,
# inject context to run /review-bugbot and /review-security.

$ErrorActionPreference = "Stop"

try {
    # Consume stdin (sessionStart payload); unused but required by hooks protocol
    $null = [Console]::In.ReadToEnd()

    $now = Get-Date
    if ($now.DayOfWeek -ne [DayOfWeek]::Wednesday) {
        Write-Output "{}"
        exit 0
    }
    if ($now.Hour -lt 12) {
        Write-Output "{}"
        exit 0
    }

    $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    $stateDir = Join-Path $PSScriptRoot "state"
    if (-not (Test-Path $stateDir)) {
        New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    }
    $stampPath = Join-Path $stateDir "weekly-review-stamp.json"

    $cal = [System.Globalization.CultureInfo]::InvariantCulture.Calendar
    $week = $cal.GetWeekOfYear(
        $now,
        [System.Globalization.CalendarWeekRule]::FirstFourDayWeek,
        [DayOfWeek]::Monday
    )
    $weekKey = "{0:D4}-W{1:D2}" -f $now.Year, $week

    $lastSha = $null
    if (Test-Path $stampPath) {
        $stamp = Get-Content -Raw -Path $stampPath | ConvertFrom-Json
        if ($stamp.weekKey -eq $weekKey) {
            Write-Output "{}"
            exit 0
        }
        if ($stamp.lastCommitSha) {
            $lastSha = [string]$stamp.lastCommitSha
        }
    }

    Push-Location $repoRoot
    try {
        $gitOk = git rev-parse --is-inside-work-tree 2>$null
        if ($gitOk -ne "true") {
            Write-Output "{}"
            exit 0
        }

        $headSha = (git rev-parse HEAD 2>$null).Trim()
        $dirty = git status --porcelain 2>$null
        $hasDirty = -not [string]::IsNullOrWhiteSpace($dirty)

        $hasCommits = $false
        $changeSummary = ""
        if ($lastSha) {
            $range = "${lastSha}..HEAD"
            $log = git log --oneline $range 2>$null
            if (-not [string]::IsNullOrWhiteSpace($log)) {
                $hasCommits = $true
                $changeSummary = ($log | Select-Object -First 15) -join "`n"
            }
        }
        else {
            # First run: treat commits in last 7 days as "доработки"
            $log = git log --oneline --since="7 days ago" 2>$null
            if (-not [string]::IsNullOrWhiteSpace($log)) {
                $hasCommits = $true
                $changeSummary = ($log | Select-Object -First 15) -join "`n"
            }
        }

        if (-not $hasCommits -and -not $hasDirty) {
            Write-Output "{}"
            exit 0
        }

        @{
            weekKey       = $weekKey
            lastCommitSha = $headSha
            ranAt         = $now.ToString("o")
        } | ConvertTo-Json | Set-Content -Path $stampPath -Encoding utf8

        $parts = @()
        if ($hasCommits) {
            $parts += "Recent commits:`n$changeSummary"
        }
        if ($hasDirty) {
            $parts += "Uncommitted changes present (git status --porcelain non-empty)."
        }
        $detail = $parts -join "`n`n"

        $context = @"
SCHEDULED WEEKLY PROJECT REVIEW (Wednesday >= 12:00 local).
Git changes were detected since the last weekly review stamp.

$detail

Required actions for this session (do them now, in order):
1. Run /review-bugbot on the current branch / working tree changes.
2. Run /review-security on the same scope.
3. Summarize findings: critical / suggestions / nice-to-have.
4. Do not edit project code unless the user explicitly asks.

If a review skill is unavailable, say so and perform an equivalent manual review for bugs and security.
"@

        $payload = @{ additional_context = $context } | ConvertTo-Json -Compress
        Write-Output $payload
        exit 0
    }
    finally {
        Pop-Location
    }
}
catch {
    # Fail open: never block session start
    Write-Output "{}"
    exit 0
}
