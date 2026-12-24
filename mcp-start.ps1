# Startet den MCP-Server für ein KI-Programm. Der Zugangsschlüssel liegt per Windows-DPAPI verschlüsselt im Benutzerprofil
# und lässt sich nur mit demselben Windows-Konto auf diesem Rechner lesen.
#   Schlüssel speichern: .\mcp-start.ps1 -Speichern
param([switch]$Speichern, [string]$Name = 'standard')
$ErrorActionPreference = 'Stop'
if ($Name -notmatch '^[\w-]{1,40}$') { throw 'Name: nur Buchstaben, Ziffern, Unterstrich und Bindestrich.' }
$datei = Join-Path $env:LOCALAPPDATA "doc-guard\mcp-$Name.xml"
if ($Speichern) {
    New-Item -ItemType Directory -Force (Split-Path $datei) | Out-Null
    Read-Host 'Zugangsschlüssel' -AsSecureString | Export-Clixml $datei
    "Gespeichert: $datei"
    return
}
if (-not (Test-Path $datei)) { [Console]::Error.WriteLine("Kein Schlüssel gespeichert. Zuerst: mcp-start.ps1 -Speichern -Name $Name"); exit 1 }
$env:DOCGUARD_TOKEN = [Net.NetworkCredential]::new('', (Import-Clixml $datei)).Password
$env:PYTHONPATH = $PSScriptRoot
& "$PSScriptRoot\.venv\Scripts\python.exe" -m docguard mcp
exit $LASTEXITCODE
