# Registers (or updates) one Windows Task Scheduler task that starts a long-running script when you sign in,
# keeps it running with no time limit, restarts it if it fails, and never runs two copies at once.
# Only the task named by -TaskName is touched.
#
# The task uses LogonType Interactive: it runs only while you are signed in to Windows (locked is fine).
# It does not run before sign-in. For that, see Enable-ForeverTaskAtStartup.ps1.
#
# Examples:
#   .\Register-ForeverTask.ps1 -TaskName "My Radio" -Interpreter "$PWD\.venv\Scripts\pythonw.exe" `
#       -ScriptPath "$PWD\radio247.py" -Arguments "-c station.toml"
#   .\Register-ForeverTask.ps1 -TaskName "My Job" -ScriptPath "C:\Tools\job.ps1" -NoStart
#   .\Register-ForeverTask.ps1 -TaskName "My Radio" -Remove
param(
    [Parameter(Mandatory = $true)][string]$TaskName,
    [string]$ScriptPath = "",
    [string]$Interpreter = "",
    [string]$Arguments = "",
    [string]$WorkingDirectory = "",
    [string]$Description = "Long-running script, restarted on failure.",
    [switch]$NoStart,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed $TaskName"
    return
}

if (-not $ScriptPath -and -not $Interpreter) { throw "Give -ScriptPath, -Interpreter, or both." }
if ($ScriptPath) {
    if (-not (Test-Path -LiteralPath $ScriptPath)) { throw "Script not found: $ScriptPath" }
    $ScriptPath = (Resolve-Path -LiteralPath $ScriptPath).Path
}

# What the task runs
$quotedScript = if ($ScriptPath) { '"' + $ScriptPath + '"' } else { "" }
if ($Interpreter) {
    $cmd = Get-Command $Interpreter -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Interpreter not found: $Interpreter" }
    $execute = $cmd.Source
    $argLine = ($quotedScript + " " + $Arguments).Trim()
} elseif ($ScriptPath -like "*.ps1") {
    $execute = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $argLine = ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " + $quotedScript + " " + $Arguments).Trim()
} elseif ($ScriptPath -like "*.exe") {
    $execute = $ScriptPath
    $argLine = $Arguments
} else {
    throw "No -Interpreter given for $ScriptPath. For Python use pythonw.exe (no console window), e.g. -Interpreter .venv\Scripts\pythonw.exe"
}

if (-not $WorkingDirectory) {
    $WorkingDirectory = if ($ScriptPath) { Split-Path -Parent $ScriptPath } else { (Get-Location).Path }
}
if (-not (Test-Path -LiteralPath $WorkingDirectory)) { throw "Working directory not found: $WorkingDirectory" }

$user = "$env:USERDOMAIN\$env:USERNAME"
if ($argLine) {
    $action = New-ScheduledTaskAction -Execute $execute -Argument $argLine -WorkingDirectory $WorkingDirectory
} else {
    $action = New-ScheduledTaskAction -Execute $execute -WorkingDirectory $WorkingDirectory
}
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description $Description -Force | Out-Null
Write-Host "Registered $TaskName (at sign-in, restarts on failure up to 999 times, 1 minute apart, no time limit)."
Write-Host "  Runs: $execute $argLine"
Write-Host "  In:   $WorkingDirectory"

if (-not $NoStart) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started."
}
