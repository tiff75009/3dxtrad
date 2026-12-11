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
from pathlib import Path
from urllib.parse import urlsplit

REPO = "tiff75009/3dxtrad"
SETUP = "3dxtrad-setup-x64.exe"
VERSION = re.compile(r"v?(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
SHA256 = re.compile(r"sha256:([a-f0-9]{64})")
MAX_BYTES = 400 * 1024 * 1024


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


def request(url, current):
    return urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": f"3dxtrad/{current}"},
    )


def latest_release(current):
    with urllib.request.urlopen(request(f"https://api.github.com/repos/{REPO}/releases/latest", current),
                                timeout=10) as response:
        release = json.load(response)
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise ValueError("La publication GitHub est indisponible.")
    tag = release.get("tag_name")
    if version_parts(tag) <= version_parts(current):
        return None
    assets = release.get("assets", [])
    download = f"https://github.com/{REPO}/releases/download/{tag}/{SETUP}"
    for asset in assets:
        if asset.get("name") != SETUP or asset.get("state") != "uploaded":
            continue
        digest = SHA256.fullmatch(asset.get("digest") or "")
        size = asset.get("size")
        if (digest and type(size) is int and 0 < size <= MAX_BYTES
                and asset.get("browser_download_url") == download):
            return tag, (download, size, digest[1])
    return tag, None


def update_error(operation):
    try:
        return operation()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            text = "Aucune version stable trouvée sur GitHub."
        elif error.code in {403, 429}:
            text = "GitHub limite les vérifications. Réessaie dans quelques minutes."
        else:
            text = f"GitHub est indisponible (HTTP {error.code})."
    except (OSError, http.client.HTTPException):
        text = "Impossible de terminer la mise à jour. Vérifie ta connexion et l’espace disponible."
    except (UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
        text = "La réponse de GitHub est illisible."
    except ValueError as error:
        text = str(error)
    return {"status": "error", "text": text}


def check_update(current):
    def check():
        latest = latest_release(current)
        if latest is None:
            return {"status": "current"}
        tag, asset = latest
        return {"status": "available", "version": tag.removeprefix("v"),
                "url": f"https://github.com/{REPO}/releases/tag/{tag}",
                "can_install": asset is not None and can_install()}

    return update_error(check)


def download_update(current, expected):
    def download():
        if not can_install():
            raise ValueError("Installe d’abord 3dxtrad avec l’installateur Windows.")
        latest = latest_release(current)
        if latest is None or latest[0].removeprefix("v") != expected:
            raise ValueError("La version disponible a changé. Vérifie de nouveau les mises à jour.")
        _, asset = latest
        if asset is None:
            raise ValueError("L’installateur vérifiable est indisponible.")
        url, size, digest = asset
        directory = Path(tempfile.mkdtemp(prefix="3dxtrad-update-"))
        path = directory / SETUP
        verified = False
        try:
            with urllib.request.urlopen(request(url, current), timeout=30) as response:
                target = urlsplit(response.geturl())
                allowed = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
                if target.scheme != "https" or target.hostname not in allowed:
                    raise ValueError("L’adresse de téléchargement est inattendue.")
                received = 0
                checksum = hashlib.sha256()
                with path.open("xb") as file:
                    while block := response.read(1024 * 1024):
                        received += len(block)
                        if received > size:
                            raise ValueError("La taille de l’installateur est incorrecte.")
                        file.write(block)
                        checksum.update(block)
            if received != size or checksum.hexdigest() != digest:
                raise ValueError("La vérification de l’installateur a échoué. Réessaie le téléchargement.")
            verified = True
            return {"status": "ready", "path": str(path)}
        finally:
            if not verified:
                path.unlink(missing_ok=True)
                directory.rmdir()

    return update_error(download)
