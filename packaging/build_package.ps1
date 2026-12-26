<#
.SYNOPSIS
  Stage, verify, optionally Authenticode-sign, package (portable ZIP + optional WiX v4/v5 MSI), and emit SHA256SUMS + manifest.json for CHIEF 4.0.
#>
param(
    [string]$Version = "4.0.0",
    [string]$CertThumbprint = $env:CHIEF_SIGN_CERT_THUMBPRINT,
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $Dist "stage"

if (Test-Path $Dist) { Remove-Item -Recurse -Force $Dist }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

$CsProj = Join-Path $Root "app_win\ChiefShell.csproj"
if ((-not $SkipBuild) -and (Test-Path $CsProj)) {
    Write-Host "[1/5] Building optional native WPF wrapper (ChiefShell.exe)..."
    & dotnet restore $CsProj -nologo
    if ($LASTEXITCODE -ne 0) { throw "dotnet restore failed with exit code $LASTEXITCODE" }
    & dotnet build $CsProj -c Release --no-restore -nologo
    if ($LASTEXITCODE -ne 0) { throw "dotnet build failed with exit code $LASTEXITCODE" }
    $BuiltDir = Join-Path $Root "app_win\bin\Release\net10.0-windows"
    if (Test-Path $BuiltDir) {
        Copy-Item "$BuiltDir\*" $Stage -Recurse -Force
    }
} else {
    Write-Host "[1/5] Staging CHIEF $Version Python + Edge Holographic HUD runtime..."
}

foreach ($item in @("chief.py", "chief.bat", "start_chief.vbs", "pyproject.toml", "README.md", "ROADMAP.md")) {
    $srcPath = Join-Path $Root $item
    if (Test-Path $srcPath) { Copy-Item $srcPath $Stage -Force }
}
Copy-Item (Join-Path $Root "chief") (Join-Path $Stage "chief") -Recurse -Force -Exclude @("__pycache__", "*.pyc")
Copy-Item (Join-Path $Root "src") (Join-Path $Stage "src") -Recurse -Force -Exclude @("__pycache__", "*.pyc")
if (Test-Path (Join-Path $Root "docs")) {
    Copy-Item (Join-Path $Root "docs") (Join-Path $Stage "docs") -Recurse -Force
}

function Invoke-CodeSign([string]$FilePath) {
    if ((-not $CertThumbprint) -or (-not (Test-Path $FilePath))) { return }
    $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if (-not $signtool) { throw "signtool.exe not found on PATH while CHIEF_SIGN_CERT_THUMBPRINT was provided." }
    & $signtool.Source sign /sha1 $CertThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $FilePath
}

Write-Host "[2/5] Generating rollback integrity manifest.json..."
$ManifestFiles = @{}
Get-ChildItem -Path $Stage -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($Stage.Length + 1).Replace("\", "/")
    $ManifestFiles[$rel] = (Get-FileHash -Algorithm SHA256 -Path $_.FullName).Hash.ToLowerInvariant()
}
$ManifestJson = @{ version = $Version; files = $ManifestFiles } | ConvertTo-Json -Depth 5
Set-Content -Path (Join-Path $Stage "manifest.json") -Value $ManifestJson -Encoding UTF8

Write-Host "[3/5] Creating portable archive..."
$ZipPath = Join-Path $Dist "Chief-$Version-windows-x64.zip"
Compress-Archive -Path "$Stage\*" -DestinationPath $ZipPath -Force

Write-Host "[4/5] Building MSI installer (if WiX v4/v5 CLI installed)..."
$wix = Get-Command wix -ErrorAction SilentlyContinue
$Artifacts = @($ZipPath)
if ($wix) {
    $MsiPath = Join-Path $Dist "Chief-$Version-windows-x64.msi"
    & $wix.Source build (Join-Path $PSScriptRoot "chief.wxs") -o $MsiPath
    Invoke-CodeSign $MsiPath
    $Artifacts += $MsiPath
} else {
    Write-Host "  (WiX CLI not installed; portable ZIP staged cleanly.)"
}

Write-Host "[5/5] Generating SHA256SUMS..."
$SumsPath = Join-Path $Dist "SHA256SUMS"
$Lines = foreach ($file in $Artifacts) {
    $hash = (Get-FileHash -Algorithm SHA256 -Path $file).Hash.ToLowerInvariant()
    "$hash  $(Split-Path -Leaf $file)"
}
Set-Content -Path $SumsPath -Value $Lines -Encoding UTF8
Write-Host "Done! Artifacts and SHA256SUMS written to $Dist"
