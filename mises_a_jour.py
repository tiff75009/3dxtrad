"""Vérification et téléchargement des mises à jour officielles de 3dxtrad."""

import hashlib
import http.client
import json
import re
import sys
import tempfile
import urllib.error
import urllib.request
import winreg
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

REPO = "tiff75009/3dxtrad"
SETUP = "3dxtrad-setup-x64.exe"
MANIFEST = "3dxtrad-update.json"
RELEASES = f"https://github.com/{REPO}/releases"
VERSION = re.compile(r"v?(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
SHA256 = re.compile(r"sha256:([a-f0-9]{64})")
# Ten offline models are bundled since 0.2.21 (~827 MiB compressed).
MAX_BYTES = 1536 * 1024 * 1024
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


@dataclass(frozen=True)
class Release:
    tag: str
    size: int = 0
    digest: str = ""

    @property
    def version(self):
        return self.tag.removeprefix("v")

    def asset_url(self, name):
        return f"{RELEASES}/download/{self.tag}/{name}"


def version_parts(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Le numéro de version publié sur GitHub est invalide.")
    return tuple(map(int, match.groups()))


def can_install():
    root = Path(__file__).resolve().parent.parent
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\RommIA3dxtrad") as key:
            path, _ = winreg.QueryValueEx(key, "InstallLocation")
        return (Path(path).resolve() == root
                and Path(sys.executable).resolve() == root / "runtime" / "python" / "python.exe"
                and (root / "3dxtrad.exe").is_file()
                and (root / "Desinstaller.exe").is_file())
    except OSError:
        return False


def request(url, current, accept="*/*"):
    return urllib.request.Request(
        url, headers={"Accept": accept, "User-Agent": f"3dxtrad/{current}"},
    )


def verify_download_host(response):
    target = urlsplit(response.geturl())
    if target.scheme != "https" or target.hostname not in DOWNLOAD_HOSTS:
        raise ValueError("L’adresse de téléchargement est inattendue.")


def release_info(tag, size, digest):
    version_parts(tag)
    if type(size) is not int or not 0 < size <= MAX_BYTES:
        raise ValueError("La taille de l’installateur est incorrecte.")
    if match := SHA256.fullmatch(digest or ""):
        return Release(tag, size, match[1])
    return Release(tag)


def release_manifest(current):
    with urllib.request.urlopen(request(f"{RELEASES}/latest/download/{MANIFEST}", current),
                                timeout=10) as response:
        verify_download_host(response)
        document = json.loads(response.read(4096))
    if not isinstance(document, dict) or document.get("file") != SETUP:
        raise ValueError("Le fichier de mise à jour est invalide.")
    release = release_info(document.get("tag"), document.get("size"), document.get("digest"))
    if not release.digest:
        raise ValueError("L’empreinte de l’installateur est absente ou invalide.")
    return release


def legacy_release(current):
    url = f"https://api.github.com/repos/{REPO}/releases/latest"
    with urllib.request.urlopen(request(url, current, "application/vnd.github+json"),
                                timeout=10) as response:
        release = json.load(response)
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise ValueError("La publication GitHub est indisponible.")
    tag = release.get("tag_name")
    version_parts(tag)
    for asset in release.get("assets", []):
        if (asset.get("name") == SETUP and asset.get("state") == "uploaded"
                and asset.get("browser_download_url") == Release(tag).asset_url(SETUP)):
            return release_info(tag, asset.get("size"), asset.get("digest"))
    return Release(tag)


def latest_release(current):
    try:
        return release_manifest(current)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
    return legacy_release(current)


def update_error(operation):
    try:
        return operation()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            text = "Aucune version stable trouvée sur GitHub."
        elif error.code in {403, 429}:
            text = "GitHub a refusé la requête. Réessaie plus tard ou ouvre la publication GitHub."
        else:
            text = f"GitHub est indisponible (HTTP {error.code})."
    except (OSError, http.client.HTTPException):
        text = "Impossible de terminer la mise à jour. Vérifie ta connexion et l’espace disponible."
    except (UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
        text = "La réponse de GitHub est illisible."
    except ValueError as error:
        text = str(error)
    return {"status": "error", "text": text}


class Updater:
    def __init__(self):
        self.offered = None

    def check(self, current):
        def check():
            release = latest_release(current)
            if version_parts(release.tag) <= version_parts(current):
                self.offered = None
                return {"status": "current"}
            self.offered = release
            return {"status": "available", "version": release.version,
                    "url": f"{RELEASES}/tag/{release.tag}",
                    "can_install": bool(release.digest) and can_install()}

        return update_error(check)

    def download(self, current, expected, progress):
        return update_error(lambda: self._download(current, expected, progress))

    def _download(self, current, expected, progress):
        release = self.offered
        if (release is None or release.version != expected or not release.digest
                or version_parts(release.tag) <= version_parts(current)):
            raise ValueError("Vérifie de nouveau la version à installer.")
        if not can_install():
            raise ValueError("Installe d’abord 3dxtrad avec l’installateur Windows.")
        directory = Path(tempfile.mkdtemp(prefix="3dxtrad-update-"))
        path = directory / SETUP
        verified = False
        try:
            progress(0, release.size)
            request_exe = request(release.asset_url(SETUP), current, "application/octet-stream")
            with urllib.request.urlopen(request_exe, timeout=30) as response:
                verify_download_host(response)
                received = 0
                checksum = hashlib.sha256()
                with path.open("xb") as file:
                    while block := response.read(1024 * 1024):
                        received += len(block)
                        if received > release.size:
                            raise ValueError("La taille de l’installateur est incorrecte.")
                        file.write(block)
                        checksum.update(block)
                        progress(received, release.size)
            if received != release.size or checksum.hexdigest() != release.digest:
                raise ValueError("La vérification de l’installateur a échoué. Réessaie le téléchargement.")
            verified = True
            return {"status": "ready", "path": str(path)}
        finally:
            if not verified:
                path.unlink(missing_ok=True)
                directory.rmdir()
