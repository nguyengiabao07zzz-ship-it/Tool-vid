$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskExe = Join-Path $PSScriptRoot 'VideoStudio.exe'
if (Test-Path -LiteralPath $taskExe) {
    & (Join-Path $PSScriptRoot 'Validate-Package.ps1') | Out-Null
    Start-Process -FilePath $taskExe -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    exit
}
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    $taskCommand = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if (-not $taskCommand) { throw 'Install Python 3.12 with Tcl/Tk, then follow README.md.' }
    $taskPython = $taskCommand.Source
}
Start-Process -FilePath $taskPython -ArgumentList @('app.py') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
