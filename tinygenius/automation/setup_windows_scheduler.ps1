<#
.SYNOPSIS
    Manage Windows Scheduled Tasks for Tiny Genius 6x/day (6-Playlist) Shorts & Reels automation.
.PARAMETER Status
    Display current status of all 6 Tiny Genius daily slot tasks.
.PARAMETER Install
    Register all 6 daily scheduled tasks (07:30, 10:30, 13:30, 16:30, 19:00, 21:00) with StartWhenAvailable catch-up.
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

$LegacyNames = @("TinyGenius_Morning_0730", "TinyGenius_Afternoon_1630")
$Tasks = @(
    @{ Name = "TinyGenius_Slot1_0730"; Time = "07:30"; Desc = "Tiny Genius 07:30 IST - Sacred Devi Maa & Indian God Stories" },
    @{ Name = "TinyGenius_Slot2_1030"; Time = "10:30"; Desc = "Tiny Genius 10:30 IST - Indian History & World Wonders" },
    @{ Name = "TinyGenius_Slot3_1330"; Time = "13:30"; Desc = "Tiny Genius 13:30 IST - Amazing Animals & Cool Inventions" },
    @{ Name = "TinyGenius_Slot4_1630"; Time = "16:30"; Desc = "Tiny Genius 16:30 IST - Science & Everyday Mysteries" },
    @{ Name = "TinyGenius_Slot5_1900"; Time = "19:00"; Desc = "Tiny Genius 19:00 IST - Space & Cosmic Adventures" },
    @{ Name = "TinyGenius_Slot6_2100"; Time = "21:00"; Desc = "Tiny Genius 21:00 IST - Magical Mathematics & Brain Tricks" }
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
