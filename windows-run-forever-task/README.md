# windows-run-forever-task

Keep one long-running script (a stream, a bot, a watcher) running on Windows: start it when you sign in, restart it when it crashes, never time it out, and never run two copies.

## The problem

Task Scheduler's defaults are wrong for a process that should run forever: tasks stop after 3 days, stop on battery, do not restart on failure, and can start a second copy. Setting all of this by hand in the GUI is easy to get wrong and hard to repeat.

## Why this approach

Task Scheduler is built into Windows, survives reboots, and needs no extra service wrapper. One script sets every option in one go and can be re-run safely (it updates the task in place with `-Force`).

## Requirements (all free)

- Windows 10 or 11 with Windows PowerShell 5.1 (built in)
- The script you want to keep running, and its interpreter (for Python, use `pythonw.exe` so no console window opens)
- Administrator rights only for the optional `Enable-ForeverTaskAtStartup.ps1`

## What the task does

`Register-ForeverTask.ps1` creates a task with:

| Setting | Value |
|---|---|
| Trigger | At sign-in of the current user |
| Logon type | Interactive: runs only while you are signed in (a locked screen is fine). It does not run before sign-in or after sign-out. |
| Run level | Limited (not elevated) |
| Execution time limit | None |
| Restart on failure | Up to 999 times, 1 minute apart |
| Multiple instances | Ignore new (only one copy runs) |
| Battery | Starts and keeps running on battery |
| Missed start | Runs as soon as possible after a missed start |

Restart on failure is Task Scheduler's own setting, and it does not restart a task that exited cleanly (code 0): it stays stopped until the next sign-in. Whether a given non-zero exit counts as a failure is decided by Task Scheduler, so test it once by killing your process and watching `Get-ScheduledTaskInfo`. The most robust pattern is a script that handles its own retries internally and rarely exits at all.

## Setup and usage

If scripts are blocked, run with `powershell -ExecutionPolicy Bypass -File .\Register-ForeverTask.ps1 ...` or unblock the files with `Unblock-File`.

Python script in a virtual environment:

```powershell
.\Register-ForeverTask.ps1 -TaskName "My Radio" `
    -Interpreter "$env:USERPROFILE\my-radio\.venv\Scripts\pythonw.exe" `
    -ScriptPath "$env:USERPROFILE\my-radio\radio247.py" `
    -Arguments "-c station.toml"
```

A PowerShell script (run hidden with `-ExecutionPolicy Bypass`):

```powershell
.\Register-ForeverTask.ps1 -TaskName "My Watcher" -ScriptPath "$env:USERPROFILE\scripts\watch.ps1"
```

Register without starting it now: add `-NoStart`.

Check it: `Get-ScheduledTask -TaskName "My Radio" | Get-ScheduledTaskInfo` (shows last run time and last result).

### Optional: also start at boot, before sign-in

From an elevated PowerShell:

```powershell
.\Enable-ForeverTaskAtStartup.ps1 -TaskName "My Radio"
```

This switches the task to LogonType S4U ("run whether user is logged on or not", "do not store password") and adds an at-startup trigger with a 1 minute delay (`-StartupDelayMinutes`), keeping the sign-in trigger. No password is stored. Trade-offs: the process has no visible desktop, and it cannot use your credentials for network shares or other authenticated network resources. Normal internet access works. Re-running `Register-ForeverTask.ps1` later switches the task back to Interactive.

## Remove the task

```powershell
.\Register-ForeverTask.ps1 -TaskName "My Radio" -Remove
```

or directly:

```powershell
Stop-ScheduledTask -TaskName "My Radio"
Unregister-ScheduledTask -TaskName "My Radio" -Confirm:$false
```

## Parameters

| Parameter | Meaning |
|---|---|
| `-TaskName` | Task name (required). Only this task is touched. |
| `-ScriptPath` | Script or `.exe` to run. `.ps1` files run through Windows PowerShell automatically. |
| `-Interpreter` | Program that runs the script, such as `pythonw.exe` or `node.exe`. Required for anything that is not `.ps1` or `.exe`. |
| `-Arguments` | Extra arguments after the script path. |
| `-WorkingDirectory` | Start folder. Defaults to the script's folder. |
| `-Description` | Task description shown in Task Scheduler. |
| `-NoStart` | Register only; do not start now. |
| `-Remove` | Stop and delete the task. |

## Limitations

- Without the optional startup step, nothing runs until you sign in.
- After 999 failed restarts the task gives up until the next sign-in (or boot, with the startup step).
- A script that hangs without exiting is not detected; give your script its own watchdog.
- `-Arguments` is passed as one string; quote paths with spaces inside it yourself.
- The scripts were syntax-checked but this repo does not include an automated test that registers a real task.

Licence: MIT (see repo root)
