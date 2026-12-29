<#
.SYNOPSIS
  One-line PowerShell installer for Chief on Windows 10/11 x64 with SHA-256 verification.
.EXAMPLE
  irm https://raw.githubusercontent.com/dhanushmanjith6-droid/cheif-/main/packaging/install.ps1 | iex
#>
param(
    [string]$Version = "4.0.0",
    [string]$Repo = "dhanushmanjith6-droid/cheif-",
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\Chief"
)

$ErrorActionPreference = "Stop"
$BaseUrl = "https://github.com/$Repo/releases/download/v$Version"
$ZipName = "Chief-$Version-windows-x64.zip"
$TmpDir  = Join-Path $env:TEMP "chief-install-$PID"
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null

try {
    $ZipPath  = Join-Path $TmpDir $ZipName
    $SumsPath = Join-Path $TmpDir "SHA256SUMS"

    Write-Host "Downloading $ZipName and SHA256SUMS from $BaseUrl..."
    Invoke-WebRequest -Uri "$BaseUrl/$ZipName" -OutFile $ZipPath -UseBasicParsing
    Invoke-WebRequest -Uri "$BaseUrl/SHA256SUMS" -OutFile $SumsPath -UseBasicParsing

    $ExpectedLine = Get-Content $SumsPath | Where-Object { $_ -match [regex]::Escape($ZipName) } | Select-Object -First 1
    if (-not $ExpectedLine) { throw "Could not find $ZipName in SHA256SUMS." }
    $ExpectedHash = ($ExpectedLine -split "\s+")[0].Trim().ToLowerInvariant()
    $ActualHash   = (Get-FileHash -Algorithm SHA256 -Path $ZipPath).Hash.ToLowerInvariant()

    if ($ActualHash -ne $ExpectedHash) {
        throw "SHA-256 checksum mismatch! Expected $ExpectedHash, got $ActualHash. Refusing to install."
    }
    Write-Host "SHA-256 verified ($ActualHash)."

    if (Test-Path $InstallDir) { Remove-Item -Recurse -Force $InstallDir }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Expand-Archive -Path $ZipPath -DestinationPath $InstallDir -Force

    # Add to User PATH if not already present.
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($UserPath -notlike "*$InstallDir*") {
        [Environment]::SetEnvironmentVariable("Path", "$UserPath;$InstallDir", "User")
    }

    Write-Host "Chief v$Version installed to $InstallDir."
    Write-Host "Run 'start_chief.vbs', 'chief.bat', or 'chief doctor' to verify readiness."
} finally {
    Remove-Item -Recurse -Force $TmpDir -ErrorAction SilentlyContinue
}
