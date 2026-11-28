# Optional second step: makes a task registered by Register-ForeverTask.ps1 also start when the PC boots,
# before anyone signs in. Needs an elevated PowerShell (Run as administrator):
#   & ".\Enable-ForeverTaskAtStartup.ps1" -TaskName "My Radio"
#
# It switches the task to "run whether user is logged on or not" with "do not store password" (LogonType S4U),
# so no password is asked for or saved. Trade-offs of S4U: the task has no visible window or desktop, and it
# cannot use your Windows credentials for network shares or other authenticated network resources (ordinary
# internet access works). It keeps the at-sign-in trigger too; only one copy ever runs at a time.
param(
    [Parameter(Mandatory = $true)][string]$TaskName,
    [int]$StartupDelayMinutes = 1
)

$ErrorActionPreference = "Stop"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Run this from an elevated PowerShell (Run as administrator)." }

$null = Get-ScheduledTask -TaskName $TaskName   # fails clearly if the task does not exist

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
$triggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn -User $user))
$triggers[0].Delay = "PT$($StartupDelayMinutes)M"   # give the network a moment after boot

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Set-ScheduledTask -TaskName $TaskName -Principal $principal -Trigger $triggers | Out-Null
$t = Get-ScheduledTask -TaskName $TaskName
$t.Settings.MultipleInstances = "IgnoreNew"
Set-ScheduledTask -InputObject $t | Out-Null
Start-ScheduledTask -TaskName $TaskName

$t = Get-ScheduledTask -TaskName $TaskName
$kinds = ($t.Triggers | ForEach-Object { $_.CimClass.CimClassName -replace 'MSFT_Task', '' -replace 'Trigger', '' }) -join ', '
Write-Host ("Logon type: " + $t.Principal.LogonType + "   Triggers: " + $kinds) -ForegroundColor Green
Write-Host "Done. $TaskName now also starts at boot."
