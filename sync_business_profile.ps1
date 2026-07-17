$ErrorActionPreference = "Stop"

$workspace = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$sourceRoot = "C:\Users\Zeeshan\AppData\Local\Google\Chrome\User Data"
$source = Join-Path $sourceRoot "Profile 1"
$targetRoot = Join-Path $workspace "chrome_business_profile"
$target = Join-Path $targetRoot "Profile 1"

if (-not (Test-Path -LiteralPath $source)) {
    throw "Chrome Profile 1 was not found at $source"
}
if (-not $target.StartsWith($workspace, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to copy outside the project workspace."
}

Write-Host "Close every normal Chrome window before continuing."
New-Item -ItemType Directory -Path $target -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $sourceRoot "Local State") `
    -Destination (Join-Path $targetRoot "Local State") -Force

$excluded = @(
    (Join-Path $source "Cache"),
    (Join-Path $source "Code Cache"),
    (Join-Path $source "GPUCache"),
    (Join-Path $source "DawnCache"),
    (Join-Path $source "GrShaderCache"),
    (Join-Path $source "ShaderCache"),
    (Join-Path $source "Media Cache"),
    (Join-Path $source "Service Worker\CacheStorage"),
    (Join-Path $source "Service Worker\ScriptCache"),
    (Join-Path $source "blob_storage"),
    (Join-Path $source "Crashpad")
)

$arguments = @(
    $source, $target, "/E", "/COPY:DAT", "/DCOPY:DAT",
    "/R:1", "/W:1", "/XJ", "/NFL", "/NDL", "/NP", "/XD"
) + $excluded

& robocopy @arguments
$copyCode = $LASTEXITCODE
if ($copyCode -gt 7) {
    throw "Profile copy was incomplete (robocopy exit $copyCode). Close Chrome fully and run this script again."
}

$files = Get-ChildItem -LiteralPath $targetRoot -Recurse -File
$sizeMb = [math]::Round((($files | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "Lightweight Business profile synchronized: $sizeMb MB"
