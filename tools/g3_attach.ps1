<#
.SYNOPSIS
  Attache les DJI Goggles 3 (2ca3:0020) a WSL via usbipd-win.

.DESCRIPTION
  A lancer dans un PowerShell ADMINISTRATEUR (bind/attach).
  Cherche la ligne 2ca3:0020 dans `usbipd list`, la partage (bind) si besoin,
  puis l'attache a WSL (attach --wsl). Affiche ensuite la commande WSL a lancer.

  La G3 doit etre branchee en USB-C data et allumee.
  Si la G3 s'est re-enumeree (apres adb_enable.py), relance simplement ce script.

.PARAMETER BusId
  Force le BUSID (ex. 2-1) au lieu de l'auto-detection par VID:PID.

.PARAMETER Distro
  Distribution WSL cible (defaut : la distribution WSL par defaut).

.PARAMETER Detach
  Detache la G3 de WSL au lieu de l'attacher.

.EXAMPLE
  .\tools\g3_attach.ps1
  .\tools\g3_attach.ps1 -BusId 2-1
  .\tools\g3_attach.ps1 -Detach
#>
[CmdletBinding()]
param(
    [string]$BusId = "",
    [string]$Distro = "",
    [switch]$Detach
)

$ErrorActionPreference = "Stop"

function Get-UsbipdPath {
    $c = Get-Command usbipd.exe -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in @("$env:ProgramFiles\usbipd-win\usbipd.exe", "${env:ProgramFiles(x86)}\usbipd-win\usbipd.exe")) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    throw "usbipd-win introuvable. Installe-le : winget install --exact --id dorssel.usbipd-win"
}

function Get-UsbipdRows {
    param([string]$Usbipd)
    $rows = @()
    $out = & $Usbipd list 2>&1 | Out-String -Stream
    foreach ($line in $out) {
        if ($line -match '^\s*(\d+-\d+)\s+([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\s+(.+?)\s{2,}(Not shared|Shared|Attached)\s*$') {
            $rows += [pscustomobject]@{
                BusId  = $Matches[1]
                VidPid = $Matches[2].ToLower()
                Device = $Matches[3].Trim()
                State  = $Matches[4]
            }
        }
    }
    return $rows
}

$usbipd = Get-UsbipdPath
$rows = @(Get-UsbipdRows -Usbipd $usbipd)

$target = $null
if ($BusId) {
    $target = @($rows | Where-Object { $_.BusId -eq $BusId })[0]
} else {
    $target = @($rows | Where-Object { $_.VidPid -like '2ca3:*' })[0]
}

if (-not $target) {
    Write-Host "G3 introuvable dans 'usbipd list' (VID 2ca3)." -ForegroundColor Red
    Write-Host "Branche la G3 en USB-C data (allumee), puis relance ce script."
    foreach ($r in $rows) { Write-Host ("  {0}  {1}  [{2}]  {3}" -f $r.BusId, $r.VidPid, $r.State, $r.Device) }
    exit 1
}

Write-Host ("G3 : BUSID {0}  {1}  [{2}]  {3}" -f $target.BusId, $target.VidPid, $target.State, $target.Device)

if ($Detach) {
    & $usbipd detach --busid $target.BusId
    Write-Host "Detachee."
    exit 0
}

if ($target.State -eq "Not shared") {
    Write-Host "-> bind ..."
    & $usbipd bind --busid $target.BusId
}

if ($target.State -ne "Attached") {
    Write-Host "-> attach --wsl ..."
    if ($Distro) { & $usbipd attach --wsl --distribution $Distro --busid $target.BusId }
    else { & $usbipd attach --wsl --busid $target.BusId }
}

Start-Sleep -Milliseconds 800
$after = @(Get-UsbipdRows -Usbipd $usbipd | Where-Object { $_.BusId -eq $target.BusId })[0]
if ($after -and $after.State -eq "Attached") {
    Write-Host ("OK : {0} ({1}) est attachee a WSL." -f $after.BusId, $after.VidPid) -ForegroundColor Green
} else {
    Write-Host "Etat apres operation : $($after.State). Verifie 'usbipd list'." -ForegroundColor Yellow
}

# Chemin WSL du depot : C:\...\FreeFPV-main-sha1 -> /mnt/c/.../FreeFPV-main-sha1
$repo = Split-Path -Parent $PSScriptRoot
$wslRepo = "/mnt/" + $repo.Substring(0, 1).ToLower() + $repo.Substring(2).Replace('\', '/')

Write-Host ""
Write-Host "Dans WSL :"
Write-Host "  cd '$wslRepo' && bash tools/g3_up.sh --bringup --radio"
