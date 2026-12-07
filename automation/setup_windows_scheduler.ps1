<#
.SYNOPSIS
    Manage Windows Scheduled Tasks for Tiny Genius 2x/day Shorts & Reels automation.
.PARAMETER Status
    Display current status of TinyGenius_Morning_0730 and TinyGenius_Afternoon_1630 tasks.
.PARAMETER Install
    Register both daily scheduled tasks (07:30 and 16:30) with StartWhenAvailable catch-up.
.PARAMETER Uninstall
    Unregister both scheduled tasks.
#>

[CmdletBinding()]
param(
    [switch]$Status,
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$WorkspaceRoot = Split-Path -Parent $PSScriptRoot
$BatchPath = Join-Path $PSScriptRoot "run_daily.bat"

$Tasks = @(
    @{ Name = "TinyGenius_Morning_0730";   Time = "07:30"; Desc = "Tiny Genius Morning Short/Reel generation & upload" },
    @{ Name = "TinyGenius_Afternoon_1630"; Time = "16:30"; Desc = "Tiny Genius Afternoon Short/Reel generation & upload" }
)

if (-not ($Status -or $Install -or $Uninstall)) {
    $Status = $true
}

if ($Install) {
    if (-not (Test-Path $BatchPath)) {
        throw "Missing batch runner: $BatchPath"
    }
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    foreach ($t in $Tasks) {
        $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatchPath`"" -WorkingDirectory $WorkspaceRoot
        $trigger = New-ScheduledTaskTrigger -Daily -At $t.Time
        Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $trigger -Settings $settings -Description $t.Desc -Force | Out-Null
        Write-Host "[INSTALLED] $($t.Name) at $($t.Time) (StartWhenAvailable=True)"
    }
}

if ($Uninstall) {
    foreach ($t in $Tasks) {
        $existing = Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue
        if ($existing) {
            Unregister-ScheduledTask -TaskName $t.Name -Confirm:$false
            Write-Host "[REMOVED] $($t.Name)"
        } else {
            Write-Host "[NOT FOUND] $($t.Name)"
        }
    }
}

if ($Status -or $Install) {
    Write-Host "`n--- Tiny Genius Windows Scheduler Status ---"
    foreach ($t in $Tasks) {
        $existing = Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue
        if ($existing) {
            $info = Get-ScheduledTaskInfo -TaskName $t.Name -ErrorAction SilentlyContinue
            Write-Host ("{0,-28} State={1,-10} LastRun={2} NextRun={3}" -f $t.Name, $existing.State, $info.LastRunTime, $info.NextRunTime)
        } else {
            Write-Host ("{0,-28} State=NotInstalled (run with -Install to register at {1})" -f $t.Name, $t.Time)
        }
    }
}
