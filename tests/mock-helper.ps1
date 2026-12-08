param([string]$Helper, [string]$Scenario, [string]$TestRoot)
$ErrorActionPreference = 'Stop'
Import-Module Microsoft.PowerShell.Utility
$archiveModule = Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Archive\Microsoft.PowerShell.Archive.psd1'
Import-Module -Name $archiveModule
$env:LOCALAPPDATA = Join-Path $TestRoot 'localappdata'
$env:TEMP = Join-Path $TestRoot 'temp'
$env:ProgramFiles = Join-Path $TestRoot 'program-files'
Set-Item -LiteralPath 'Env:ProgramFiles(x86)' -Value (Join-Path $TestRoot 'program-files-x86')
New-Item -ItemType Directory -Path $env:LOCALAPPDATA,$env:TEMP,$env:ProgramFiles -Force | Out-Null
if ($Scenario -ne 'missing-chrome') {
  $chrome = Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
  New-Item -ItemType Directory -Path (Split-Path -Parent $chrome) -Force | Out-Null
  New-Item -ItemType File -Path $chrome -Force | Out-Null
}
$global:taskScenario = $Scenario
$global:taskLog = Join-Path $TestRoot 'calls.txt'
function Write-Call([string]$Text) { Add-Content -LiteralPath $global:taskLog -Value $Text }
function Invoke-WebRequest {
  param([switch]$UseBasicParsing, [string]$Uri, [string]$OutFile)
  throw 'A downloaded setup helper must not request a second protected download.'
}
function Start-Process {
  param([string]$FilePath, [string[]]$ArgumentList)
  Write-Call ('open ' + $FilePath + ' ' + ($ArgumentList -join ' '))
}
function Set-Clipboard {
  param([string]$Value)
  if ($Value -notlike ($env:LOCALAPPDATA + '*')) { throw 'Unexpected extension path.' }
  if (-not (Microsoft.PowerShell.Management\Test-Path -LiteralPath (Join-Path $Value 'manifest.json'))) { throw 'Manifest missing from install path.' }
  Write-Call ('clipboard ' + $Value)
}
function powershell.exe {
  Write-Call 'native-helper-mock'
  $global:LASTEXITCODE = 0
  if ($global:taskScenario -eq 'native-failure') { $global:LASTEXITCODE = 1 }
}
function wsl.exe {
  Write-Call ('wsl ' + ($args -join ' '))
  $global:LASTEXITCODE = 0
  if ($args[0] -eq '--list') {
    if ($global:taskScenario -eq 'missing-wsl-distro') { return 'other-distro' }
    return 'Ubuntu-24.04'
  }
  if ($args -contains 'wslpath') { return '/tmp/mock-installer.sh' }
  if ($global:taskScenario -eq 'linux-failure') { $global:LASTEXITCODE = 1 }
}
$body = ([IO.File]::ReadAllText($Helper) -split '(?m)^# POWERSHELL\r?$',2)[1]
if (-not $body) { throw 'Hybrid script marker failed.' }
if ($Scenario -eq 'corrupt') {
  $needle = if ($Helper -like '*MGlogWH*') { '$scriptBase64 = @''' } else { '$archiveBase64 = @''' }
  $marker = $body.IndexOf($needle, [StringComparison]::Ordinal)
  if ($marker -lt 0) { throw 'Embedded payload marker missing.' }
  $position = $body.IndexOf("`n", $marker) + 1
  if ($position -le 0) { throw 'Embedded payload is malformed.' }
  if ($body[$position] -eq "`r") { $position++ }
  $replacement = if ($body[$position] -eq 'A') { 'B' } else { 'A' }
  $body = $body.Substring(0, $position) + $replacement + $body.Substring($position + 1)
}
& ([scriptblock]::Create($body))
