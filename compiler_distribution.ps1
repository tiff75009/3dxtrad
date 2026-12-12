param(
    [string]$OutputPath = (Join-Path $PSScriptRoot '../../outputs/3dxtrad - Installation x64.exe')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$downloads = Join-Path $root '.build/distribution'
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
$icon = Join-Path $root 'interface/assets/3dxtrad.ico'
$pythonVersion = '3.13.17'
$nsisVersion = '3.13'
$venv = Join-Path $root '.venv/Scripts/python.exe'
$cargo = Get-Command cargo.exe -ErrorAction SilentlyContinue
if (!$cargo) { $cargo = Join-Path $env:USERPROFILE '.cargo/bin/cargo.exe' }

function Get-Archive($Name, $Url, $ExpectedHash) {
    $file = Join-Path $downloads $Name
    if (!(Test-Path -LiteralPath $file)) {
        & curl.exe --fail --location --silent --show-error --retry 2 --output "$file.part" $Url
        if ($LASTEXITCODE -ne 0) { throw "Échec du téléchargement de $Name." }
        Move-Item -LiteralPath "$file.part" -Destination $file
    }
    if ($ExpectedHash -and (Get-FileHash -LiteralPath $file).Hash -ne $ExpectedHash) {
        throw "L’empreinte de $Name ne correspond pas à celle attendue."
    }
    return $file
}

if (!(Test-Path -LiteralPath $venv)) { throw 'Lance Installer.cmd avant de compiler la distribution.' }
New-Item -ItemType Directory -Path $downloads -Force | Out-Null
$pythonZip = Get-Archive "python-$pythonVersion-embed-amd64.zip" "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip" '9E35319BFFEDAB8B36AD44D8F377CB4F1733BCEC257A0B6D04D94F01486DDB38'
$nsisZip = Get-Archive "nsis-$nsisVersion.zip" "https://downloads.sourceforge.net/project/nsis/NSIS%203/$nsisVersion/nsis-$nsisVersion.zip" 'BA63DFFC4410EE89193E1CB5A41989991BD77C61068DA17E3156D136B7B0B3D8'
$nsis = Join-Path $downloads "nsis-$nsisVersion/Bin/makensis.exe"
if (!(Test-Path -LiteralPath $nsis)) {
    Expand-Archive -LiteralPath $nsisZip -DestinationPath $downloads
}

$redist = Get-Archive 'vc_redist.x64.exe' 'https://aka.ms/vc14/vc_redist.x64.exe'
$signature = Get-AuthenticodeSignature -FilePath $redist
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation') {
    throw 'La signature Microsoft du runtime Visual C++ est invalide.'
}

$work = Join-Path $downloads ([guid]::NewGuid().ToString('N'))
$payload = Join-Path $work 'application'
$runtime = Join-Path $payload 'runtime'
$python = Join-Path $runtime 'python'
$packages = Join-Path $python 'packages'
$licences = Join-Path $payload 'Licences'
New-Item -ItemType Directory -Path $python,$packages,$licences,$(Split-Path -Parent $output) -Force | Out-Null
Write-Host "Préparation de la distribution dans $work"

Expand-Archive -LiteralPath $pythonZip -DestinationPath $python
Set-Content -LiteralPath (Join-Path $python 'python313._pth') -Encoding ascii -Value @('python313.zip', '.', '..', 'packages')
& $venv (Join-Path $root 'extraire_runtime_vc.py') $redist $python
if ($LASTEXITCODE -ne 0) { throw "Impossible d’extraire le runtime Visual C++." }
Copy-Item -LiteralPath (Join-Path $python 'vcruntime140.dll') -Destination $payload

$sitePackages = & $venv -c 'import sysconfig; print(sysconfig.get_path("purelib"))'
if ($LASTEXITCODE -ne 0) { throw 'Impossible de localiser les dépendances Python.' }
foreach ($name in @('ctranslate2', 'numpy', 'numpy.libs', 'sentencepiece', 'sentencepiece.libs', 'yaml', '_yaml')) {
    $path = Join-Path $sitePackages $name
    & robocopy.exe $path (Join-Path $packages $name) /E /XD __pycache__ tests test /XF '*.pyc' /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copie incomplète du module $name." }
}
foreach ($prefix in @('ctranslate2', 'numpy', 'sentencepiece', 'pyyaml')) {
    $info = Get-ChildItem -LiteralPath $sitePackages -Filter "$prefix-*.dist-info" -Directory | Select-Object -First 1
    if (!$info) { throw "Métadonnées de $prefix introuvables." }
    Copy-Item -LiteralPath $info.FullName -Destination $packages -Recurse
}

foreach ($file in @('cache_traduction.py','fournisseurs.py','memoire_jeu.py','messages_jeu.py','mises_a_jour.py','moteur.py','reponse.py','service.py','windows.py')) {
    Copy-Item -LiteralPath (Join-Path $root $file) -Destination $runtime
}
$directions = & $venv -B (Join-Path $root 'installer_modeles.py') --list
if ($LASTEXITCODE -ne 0) { throw 'Liste des modèles indisponible.' }
foreach ($direction in $directions) {
    $target = Join-Path $runtime "modeles/$direction"
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    foreach ($item in @('model','sentencepiece.model','metadata.json','installation.json')) {
        Copy-Item -LiteralPath (Join-Path $root "modeles/$direction/$item") -Destination $target -Recurse
    }
}

$thirdParty = Join-Path $downloads 'licences'
New-Item -ItemType Directory -Path $thirdParty -Force | Out-Null
$licenceUrls = @{
    'Argos-Translate.txt' = 'https://raw.githubusercontent.com/argosopentech/argos-translate/master/LICENSE'
    'OPUS-MT-CC-BY-4.0.html' = 'https://creativecommons.org/licenses/by/4.0/legalcode.en'
    'CTranslate2.txt' = 'https://raw.githubusercontent.com/OpenNMT/CTranslate2/master/LICENSE'
    'SentencePiece.txt' = 'https://raw.githubusercontent.com/google/sentencepiece/master/LICENSE'
}
foreach ($item in $licenceUrls.GetEnumerator()) {
    $file = Join-Path $thirdParty $item.Key
    if (!(Test-Path -LiteralPath $file)) {
        & curl.exe --fail --location --silent --show-error --output "$file.part" $item.Value
        if ($LASTEXITCODE -ne 0) { throw "Licence $($item.Key) introuvable." }
        Move-Item -LiteralPath "$file.part" -Destination $file
    }
    Copy-Item -LiteralPath $file -Destination $licences
}
Copy-Item -LiteralPath (Join-Path $python 'LICENSE.txt') -Destination (Join-Path $licences 'Python.txt')
Copy-Item -LiteralPath (Join-Path $downloads "nsis-$nsisVersion/COPYING") -Destination (Join-Path $licences 'NSIS.txt')
Copy-Item -LiteralPath (Join-Path $root 'README.md') -Destination (Join-Path $payload "Mode d'emploi.txt")
Set-Content -LiteralPath (Join-Path $licences 'Modeles.txt') -Encoding utf8 -Value @(
    "Modèles de traduction OPUS-MT (Helsinki-NLP) pour les paires suivantes avec l’anglais",
    ($directions -join ', '),
    'Source des modèles et attribution : https://github.com/Helsinki-NLP/OPUS-MT-train',
    'Licence des modèles : https://creativecommons.org/licenses/by/4.0/',
    'Paquets préparés par Argos Open Tech. Chaque dossier de modèle contient un fichier installation.json avec son URL et son empreinte.',
    'Les paquets sont distribués avec les composants de traduction nécessaires à ce logiciel.'
)

& $cargo build --manifest-path (Join-Path $root 'interface/Cargo.toml') --release --locked
if ($LASTEXITCODE -ne 0) { throw "Compilation de l’interface impossible." }
$application = Get-Item -LiteralPath (Join-Path $root 'interface/target/release/traducteur-3dx.exe')
$version = $application.VersionInfo.ProductVersion
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Version de 3dxtrad invalide.' }
Copy-Item -LiteralPath $application.FullName -Destination (Join-Path $payload '3dxtrad.exe')
$embedded = Join-Path $python 'python.exe'
& $embedded -B -X utf8 -c 'from moteur import Translator; t = Translator(); assert "parapluie" in t.translate("I will bring the blue umbrella.", "en-fr").casefold(); assert "train" in t.translate("Le train part dans dix minutes.", "fr-en").casefold()'
if ($LASTEXITCODE -ne 0) { throw 'La traduction hors ligne a échoué dans le moteur embarqué.' }
$candidate = Join-Path $work 'installation.exe'
& $nsis /V2 /WX /INPUTCHARSET UTF8 "/DPAYLOAD_ROOT=$payload" "/DOUTPUT_FILE=$candidate" "/DAPP_ICON=$icon" "/DAPP_VERSION=$version" (Join-Path $root 'distribution.nsi')
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $candidate)) { throw "Compilation de l’installateur impossible." }
[IO.File]::Move($candidate, [IO.Path]::GetFullPath($output), $true)
Get-Item -LiteralPath $output | Select-Object FullName,Length
Get-FileHash -LiteralPath $output -Algorithm SHA256
