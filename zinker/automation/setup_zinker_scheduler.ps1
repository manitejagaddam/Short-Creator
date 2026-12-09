<#
.SYNOPSIS
    Manage Windows Scheduled Tasks for Zinker V2 (3x/day Stickman Doodle Shorts & Reels automation).
.PARAMETER Status
    Display current status of Zinker V2 daily slot tasks.
.PARAMETER Install
    Register ZinkerV2_Morning_0900 (09:00 IST, Daily Life <20s), ZinkerV2_Afternoon_1430 (14:30 IST, Cringe/Tease), and ZinkerV2_Evening_2000 (20:00 IST, Comedy) with StartWhenAvailable catch-up.
.PARAMETER Uninstall
    Unregister Zinker V2 scheduled tasks.
#>

[CmdletBinding()]
param(
    [switch]$Status,
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$WorkspaceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$BatchPath = Join-Path $PSScriptRoot "run_zinker_daily.bat"

$Tasks = @(
    @{ Name = "ZinkerV2_Morning_0900"; Time = "09:00"; Args = "--catch-up --slot morning_0900 --live"; Desc = "Zinker V2 09:00 IST - Daily Life Doodle Stickman Short (<20s)" },
    @{ Name = "ZinkerV2_Afternoon_1430"; Time = "14:30"; Args = "--catch-up --slot afternoon_1430 --live"; Desc = "Zinker V2 14:30 IST - Cringe & Teasing Friends Stickman Short" },
    @{ Name = "ZinkerV2_Evening_2000"; Time = "20:00"; Args = "--catch-up --slot evening_2000 --live"; Desc = "Zinker V2 20:00 IST - Comedy Slapstick Doodle Stickman Short" }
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
        $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatchPath`" $($t.Args)" -WorkingDirectory $WorkspaceRoot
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
    Write-Host "`n--- Zinker V2 Windows Scheduler Status ---"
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
