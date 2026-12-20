param([switch]$FullHash)
$ErrorActionPreference = 'Stop'
$taskRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$taskManifest = Join-Path $taskRoot 'SHA256.json'
if (-not (Test-Path -LiteralPath $taskManifest)) { throw 'Missing SHA256.json. Extract the entire ZIP package.' }
$taskFiles = Get-Content -LiteralPath $taskManifest -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($taskEntry in $taskFiles.PSObject.Properties) {
    $taskPath = [IO.Path]::GetFullPath((Join-Path $taskRoot $taskEntry.Name))
    if (-not $taskPath.StartsWith($taskRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Manifest path is outside the application folder.' }
    if (-not (Test-Path -LiteralPath $taskPath -PathType Leaf)) { throw "Missing component: $($taskEntry.Name). Extract the full ZIP; do not copy the EXE alone." }
    if ($FullHash -and ((Get-FileHash -LiteralPath $taskPath -Algorithm SHA256).Hash -ne $taskEntry.Value)) { throw "Checksum mismatch: $($taskEntry.Name)." }
}
Write-Output 'Application package contains all required files.'
