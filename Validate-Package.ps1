param([switch]$FullHash)
$ErrorActionPreference = 'Stop'
$taskRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$taskManifest = Join-Path $taskRoot 'SHA256.json'
if (-not (Test-Path -LiteralPath $taskManifest)) { throw 'Thiếu SHA256.json. Giải nén lại toàn bộ gói ZIP.' }
$taskFiles = Get-Content -LiteralPath $taskManifest -Raw | ConvertFrom-Json
foreach ($taskEntry in $taskFiles.PSObject.Properties) {
    $taskPath = [IO.Path]::GetFullPath((Join-Path $taskRoot $taskEntry.Name))
    if (-not $taskPath.StartsWith($taskRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Manifest chứa đường dẫn ngoài ứng dụng.' }
    if (-not (Test-Path -LiteralPath $taskPath -PathType Leaf)) { throw "Thiếu thành phần: $($taskEntry.Name). Giải nén toàn bộ ZIP, không chép riêng EXE." }
    if ($FullHash -and ((Get-FileHash -LiteralPath $taskPath -Algorithm SHA256).Hash -ne $taskEntry.Value)) { throw "Sai checksum: $($taskEntry.Name)." }
}
Write-Output 'Gói ứng dụng đủ thành phần.'
