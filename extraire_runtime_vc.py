"""Extract the application-local x64 runtime from Microsoft's signed bundle."""

import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath


FILES = (
    "concrt140.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll",
)


def extract(bundle, destination):
    data = bundle.read_bytes()
    with tempfile.TemporaryDirectory(dir=bundle.parent) as temp:
        work = Path(temp)
        cabinets = []
        cursor = 0
        while (start := data.find(b"MSCF\0\0\0\0", cursor)) != -1:
            cursor = start + 8
            if len(data) - start < 36:
                break
            size, offset = struct.unpack_from("<I4xI", data, start + 8)
            if 36 <= offset < size <= len(data) - start:
                cabinet = work / f"payload-{len(cabinets)}.cab"
                cabinet.write_bytes(data[start:start + size])
                cabinets.append(cabinet)
                cursor = start + size
        if len(cabinets) != 2:
            raise ValueError("Format du paquet Visual C++ inattendu.")
        subprocess.run(["tar.exe", "-xf", str(cabinets[0]), "-C", str(work), "0"], check=True)
        manifest = ET.parse(work / "0")
        runtime = next(
            PureWindowsPath(item.attrib["SourcePath"]).name
            for item in manifest.iter()
            if item.tag.endswith("}Payload")
            and item.get("FilePath", "").casefold().endswith(r"vcruntimeminimum_amd64\cab1.cab")
        )
        subprocess.run(["tar.exe", "-xf", str(cabinets[1]), "-C", str(work), runtime], check=True)
        members = [f"{name}_amd64" for name in FILES]
        subprocess.run(["tar.exe", "-xf", str(work / runtime), "-C", str(work), *members], check=True)
        for name, member in zip(FILES, members):
            (destination / name).write_bytes((work / member).read_bytes())


if __name__ == "__main__":
    extract(Path(sys.argv[1]), Path(sys.argv[2]))
