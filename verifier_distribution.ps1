param(
    [string]$InstallerPath = (Join-Path $PSScriptRoot '../../outputs/3dxtrad - Installation x64.exe'),
    [switch]$SkipWindowCheck
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$installer = (Resolve-Path -LiteralPath $InstallerPath).Path
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RommIA3dxtrad'
$shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) '3dxtrad.lnk')
    (Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) '3dxtrad.lnk')
)
if ((Test-Path -LiteralPath $uninstallKey) -or ($shortcuts | Where-Object { Test-Path -LiteralPath $_ })) {
    throw "Le compte a déjà une installation. Utilise un compte Windows de test."
}

$test = Join-Path $root ('.build/distribution/test-install-' + [guid]::NewGuid().ToString('N'))
$app = Join-Path $test 'Application installée'
$executable = Join-Path $app '3dxtrad.exe'
$profile = Join-Path $test 'Profil vierge'
New-Item -ItemType Directory -Path $profile -Force | Out-Null
$ui = $null
$previous = @{}
$isolated = @{
    LOCALAPPDATA = $profile
    OPENAI_API_KEY = $null
    PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    PYTHONHOME = 'C:\missing-standalone-test'
    PYTHONPATH = 'C:\missing-standalone-test'
}
try {
    # /D must be the last argument and its value is not quoted in NSIS.
    $setup = Start-Process -FilePath $installer -ArgumentList "/S /D=$app" -Wait -PassThru -WindowStyle Hidden
    if ($setup.ExitCode -ne 0) { throw "Échec de l’installation ($($setup.ExitCode))." }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($shortcut in $shortcuts) {
        if (!(Test-Path -LiteralPath $shortcut) -or $shell.CreateShortcut($shortcut).TargetPath -ne $executable) {
            throw "Raccourci incorrect ou manquant dans $shortcut."
        }
    }
    $entry = Get-ItemProperty -LiteralPath $uninstallKey
    if ($entry.DisplayName -cne '3dxtrad' -or $entry.DisplayIcon -ne $executable) {
        throw "Le nom ou l’icône dans la liste des applications est incorrect."
    }
    $version = (Get-Item -LiteralPath $executable).VersionInfo.ProductVersion
    if ($version -ne $entry.DisplayVersion -or $version -ne (Get-Item -LiteralPath $installer).VersionInfo.ProductVersion) {
        throw 'Les numéros de version de la distribution ne correspondent pas.'
    }
    Add-Type -AssemblyName System.Drawing
    foreach ($file in @($installer, $executable)) {
        $icon = [System.Drawing.Icon]::ExtractAssociatedIcon($file)
        if (!$icon) { throw "Icône Windows introuvable dans $file." }
        $icon.Dispose()
    }

    foreach ($name in $isolated.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $isolated[$name], 'Process')
    }
    $python = Join-Path $app 'runtime/python/python.exe'
    Push-Location $env:TEMP
    try {
        @'
from itertools import permutations
from fournisseurs import Settings
from moteur import Translator
import sys

assert sys.flags.isolated
assert Settings.load().provider == "local" and not Settings.load().public()["has_key"]
t = Translator()
assert "parapluie" in t.translate("I will bring the blue umbrella.", "en-fr").casefold()
assert "train" in t.translate("Le train part dans dix minutes.", "fr-en").casefold()
samples = {
    "en": ("The train leaves in ten minutes.", "train"),
    "fr": ("Le train part dans dix minutes.", "train"),
    "it": ("Il treno parte tra dieci minuti.", "treno"),
    "es": ("El tren sale en diez minutos.", "tren"),
    "ru": ("Поезд отправляется через десять минут.", "поезд"),
    "de": ("Der Zug fährt in zehn Minuten ab.", "zug"),
}
for source, target in permutations(samples, 2):
    text = t.translate(samples[source][0], f"{source}-{target}")
    assert samples[target][1] in text.casefold(), (source, target, text)
print("Traduction hors ligne vérifiée dans les 30 sens.")
'@ | & $python -X utf8 -
        if ($LASTEXITCODE -ne 0) { throw 'Échec du test du moteur de traduction installé.' }
    } finally {
        Pop-Location
    }

    if (!$SkipWindowCheck) {
        $ui = Start-Process -FilePath $executable -WorkingDirectory $env:TEMP -PassThru -WindowStyle Hidden
        if (!$ui.WaitForInputIdle(7000)) { throw "L’interface ne répond pas." }
        $deadline = (Get-Date).AddSeconds(10)
        do {
            $ui.Refresh()
            if ($ui.HasExited) { throw "L’interface s’est arrêtée ($($ui.ExitCode))." }
            $engine = Get-CimInstance Win32_Process -Filter "ParentProcessId = $($ui.Id)" | Where-Object ExecutablePath -eq $python
            if ($engine -and $ui.MainWindowHandle -ne 0) { break }
            Start-Sleep -Milliseconds 250
        } while ((Get-Date) -lt $deadline)
        if (!$engine -or $ui.MainWindowHandle -eq 0) { throw 'Le panneau ou le moteur installé est introuvable.' }
        'Panneau installé et moteur embarqué démarrés.'
    }
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    if ($ui -and !$ui.HasExited) {
        $null = $ui.CloseMainWindow()
        if (!$ui.WaitForExit(3000)) { Stop-Process -Id $ui.Id; $null = $ui.WaitForExit(3000) }
    }
    $uninstaller = Join-Path $app 'Desinstaller.exe'
    if (Test-Path -LiteralPath $uninstaller) {
        $uninstalled = Start-Process -FilePath $uninstaller -ArgumentList "/S _?=$app" -Wait -PassThru -WindowStyle Hidden
        if ($uninstalled.ExitCode -ne 0) { throw "Échec de la désinstallation ($($uninstalled.ExitCode))." }
        if (Test-Path -LiteralPath $uninstaller) { Remove-Item -LiteralPath $uninstaller }
    }
}
if (($shortcuts | Where-Object { Test-Path -LiteralPath $_ }) -or
    (Test-Path -LiteralPath $uninstallKey) -or (Test-Path -LiteralPath $executable)) {
    throw 'La désinstallation de test est incomplète.'
}
'Désinstallation de test vérifiée.'
