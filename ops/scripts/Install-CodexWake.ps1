[CmdletBinding()]
param(
    [string]$RepoPath = 'E:\GitHub\910cpr-class-landers',
    [string]$TaskName = '910CPR Codex Wake',
    [int]$SeedCurrentTask = 0
)

$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'Invoke-CodexWake.ps1'
$loopSource = Join-Path $PSScriptRoot 'Start-CodexWakeLoop.ps1'
$installDirectory = Join-Path $env:LOCALAPPDATA '910CPR\CodexWake'
$installedScript = Join-Path $installDirectory 'Invoke-CodexWake.ps1'
$installedLoop = Join-Path $installDirectory 'Start-CodexWakeLoop.ps1'
# This installer is for a new installation only. Existing workers must be
# migrated in place under their existing lock, without resetting state or
# launching another loop.
$startupDirectory = [Environment]::GetFolderPath('Startup')
$startupLauncher = Join-Path $startupDirectory '910CPR Codex Wake.cmd'
if ((Test-Path -LiteralPath $installDirectory) -or (Test-Path -LiteralPath $startupLauncher)) {
    throw 'Existing dispatcher installation detected; use the validated in-place migration instead.'
}
# A bare issue number belongs to no authoritative queue. Do not silently
# reinterpret a legacy seed on a new installation.
if ($SeedCurrentTask -ne 0) {
    throw 'Unscoped issue seed is unsupported; use an explicitly verified repository-scoped preference.'
}
New-Item -ItemType Directory -Force -Path $installDirectory | Out-Null
Copy-Item -LiteralPath $source -Destination $installedScript -Force
Copy-Item -LiteralPath $loopSource -Destination $installedLoop -Force

Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
$launcherText = "@echo off`r`nstart `"`" /min `"$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$installedLoop`" -RepoPath `"$RepoPath`" -StateDirectory `"$installDirectory`"`r`n"
Set-Content -LiteralPath $startupLauncher -Value $launcherText -Encoding ascii

& $installedScript -RepoPath $RepoPath -CheckOnly
$process = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',$installedLoop,'-RepoPath',$RepoPath,'-StateDirectory',$installDirectory) -WindowStyle Hidden -PassThru
[pscustomobject]@{ Name = $TaskName; Type = 'Windows Startup background loop'; State = 'Started'; ProcessId = $process.Id; StartupLauncher = $startupLauncher; Script = $installedLoop }
