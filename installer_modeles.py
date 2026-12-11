import argparse
import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).with_name("modeles")
PACKAGES = {
    "en-fr": "https://data.argosopentech.com/argospm/v1/translate-en_fr-1_9.argosmodel",
    "fr-en": "https://data.argosopentech.com/argospm/v1/translate-fr_en-1_9.argosmodel",
}


def install(direction, url, archive_path):
    with zipfile.ZipFile(archive_path) as archive:
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            parts = path.parts
            if len(parts) < 2 or item.is_dir():
                continue
            filename = parts[1:]
            if any(part in {"..", "."} or ":" in part or "\\" in part for part in filename):
                raise ValueError(f"Chemin inattendu dans le modèle {direction}")
            if not (filename[0] == "model" or filename == ("sentencepiece.model",) or
                    filename == ("metadata.json",)):
                continue
            target = ROOT.joinpath(direction, *filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, target.open("wb") as file:
                shutil.copyfileobj(source, file)
    if not (ROOT / direction / "model" / "model.bin").is_file():
        raise ValueError(f"Modèle incomplet {direction}")
    metadata = json.loads((ROOT / direction / "metadata.json").read_text(encoding="utf-8"))
    if f"{metadata['from_code']}-{metadata['to_code']}" != direction:
        raise ValueError(f"Langues inattendues pour {direction}")
    print(f"{direction} installé ({url})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    ROOT.mkdir(exist_ok=True)
    for direction, url in PACKAGES.items():
        marker = ROOT / direction / "installation.json"
        if marker.is_file() and not args.force:
            print(f"{direction} déjà installé")
            continue
        marker.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            archive = Path(temp) / "modele.zip"
            print(f"Téléchargement {direction}…", flush=True)
            request = urllib.request.Request(url, headers={"User-Agent": "RommIA-Translator/1.0"})
            with urllib.request.urlopen(request, timeout=45) as source, archive.open("wb") as target:
                shutil.copyfileobj(source, target)
            with archive.open("rb") as file:
                sha256 = hashlib.file_digest(file, "sha256").hexdigest()
            install(direction, url, archive)
            marker.write_text(json.dumps({"source": url, "sha256": sha256}), encoding="utf-8")


if __name__ == "__main__":
    main()
