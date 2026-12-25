<#
.SYNOPSIS
    Manage Windows Scheduled Tasks for Tiny Genius 4x/day Shorts & Reels automation.
.PARAMETER Status
    Display current status of all 4 Tiny Genius daily slot tasks.
.PARAMETER Install
    Register all 4 daily scheduled tasks (09:30, 12:30, 16:30, 19:00) with StartWhenAvailable catch-up.
.PARAMETER Uninstall
    Unregister all Tiny Genius scheduled tasks.
#>

[CmdletBinding()]
param(
    [switch]$Status,
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$WorkspaceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$BatchPath = Join-Path $PSScriptRoot "run_daily.bat"

$LegacyNames = @(
    "TinyGenius_Morning_0730",
    "TinyGenius_Afternoon_1630",
    "TinyGenius_Slot2_1030",
    "TinyGenius_Slot3_1330",
    "TinyGenius_Slot6_2100"
)
$Tasks = @(
    @{ Name = "TinyGenius_Slot1_0730"; Time = "09:30"; Desc = "Tiny Genius 09:30 IST - Morning Story Library" },
    @{ Name = "TinyGenius_Slot2_1230"; Time = "12:30"; Desc = "Tiny Genius 12:30 IST - Tech & Inventions" },
    @{ Name = "TinyGenius_Slot4_1630"; Time = "16:30"; Desc = "Tiny Genius 16:30 IST - Sacred Devi Maa & Indian God Stories" },
    @{ Name = "TinyGenius_Slot5_1900"; Time = "19:00"; Desc = "Tiny Genius 19:00 IST - Daily Science, Space & Curiosity" }
)

if (-not ($Status -or $Install -or $Uninstall)) {
    $Status = $true
}

if ($Install) {
    if (-not (Test-Path $BatchPath)) {
        throw "Missing batch runner: $BatchPath"
    }
    foreach ($leg in $LegacyNames) {
        $old = Get-ScheduledTask -TaskName $leg -ErrorAction SilentlyContinue
        if ($old) { Unregister-ScheduledTask -TaskName $leg -Confirm:$false }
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
    foreach ($t in ($Tasks + ($LegacyNames | ForEach-Object { @{ Name = $_ } }))) {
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
