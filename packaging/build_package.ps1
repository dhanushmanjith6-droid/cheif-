<#
.SYNOPSIS
  Build, optionally Authenticode-sign, package (MSI + portable ZIP), and emit SHA256SUMS for Chief.
#>
param(
    [string]$Version = "0.3.0",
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

if (-not $SkipBuild) {
    Write-Host "[1/5] Building native Windows WPF ChiefShell.exe (Release)..."
    & dotnet restore (Join-Path $Root "app_win\ChiefShell.csproj") --configfile (Join-Path $Root "app_win\NuGet.Config") -nologo
    if ($LASTEXITCODE -ne 0) { throw "dotnet restore failed with exit code $LASTEXITCODE" }
    & dotnet build (Join-Path $Root "app_win\ChiefShell.csproj") -c Release --no-restore -nologo
    if ($LASTEXITCODE -ne 0) { throw "dotnet build failed with exit code $LASTEXITCODE" }
} else {
    Write-Host "[1/5] Using pre-built ChiefShell.exe (-SkipBuild)..."
}

$BuiltExe = Join-Path $Root "app_win\bin\Release\net10.0-windows\ChiefShell.exe"
Copy-Item (Join-Path $Root "app_win\bin\Release\net10.0-windows\*") $Stage -Recurse -Force
Copy-Item (Join-Path $Root "chief.py") $Stage -Force
Copy-Item (Join-Path $Root "chief.bat") $Stage -Force
Copy-Item (Join-Path $Root "start_chief.vbs") $Stage -Force
Copy-Item (Join-Path $Root "chief_app") (Join-Path $Stage "chief_app") -Recurse -Force
Copy-Item (Join-Path $Root "src") (Join-Path $Stage "src") -Recurse -Force

function Invoke-CodeSign([string]$FilePath) {
    if (-not $CertThumbprint) {
        Write-Host "  (Skipping Authenticode sign for $(Split-Path -Leaf $FilePath): CHIEF_SIGN_CERT_THUMBPRINT unset)"
        return
    }
    $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if (-not $signtool) { throw "signtool.exe not found on PATH while CHIEF_SIGN_CERT_THUMBPRINT was provided." }
    & $signtool.Source sign /sha1 $CertThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $FilePath
}

Write-Host "[2/5] Signing native executable (if certificate configured)..."
Invoke-CodeSign (Join-Path $Stage "ChiefShell.exe")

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
    Write-Host "  (WiX CLI not installed; portable ZIP staged. Install WiX via 'dotnet tool install --global wix' for MSI output.)"
}

Write-Host "[5/5] Generating SHA256SUMS..."
$SumsPath = Join-Path $Dist "SHA256SUMS"
$Lines = foreach ($file in $Artifacts) {
    $hash = (Get-FileHash -Algorithm SHA256 -Path $file).Hash.ToLowerInvariant()
    "$hash  $(Split-Path -Leaf $file)"
}
Set-Content -Path $SumsPath -Value $Lines -Encoding UTF8
Write-Host "Done! Artifacts and SHA256SUMS written to $Dist"
