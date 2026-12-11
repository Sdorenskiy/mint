"""Download upstream archives with SHA-256 verification; never used in offline mode."""
import hashlib
import platform
import re
import sys
import urllib.request
from pathlib import Path

NEO_NAME = "neo4j-community-5.26.35-unix.tar.gz"
NEO_SHA = "974b2233bcfe9e7527dbe9aa2e4e5bb648f84156af55d8e986b946dcbb07822b"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, target, expected):
    if not url.startswith("https://") or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("Invalid upstream URL/checksum")
    if target.exists() and digest(target) == expected:
        return
    tmp = target.with_suffix(".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as src, tmp.open("wb") as dst:
            if not src.geturl().startswith("https://"):
                raise ValueError("Insecure redirect")
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
        if digest(tmp) != expected:
            raise ValueError("Upstream checksum mismatch")
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    target = Path(sys.argv[1])
    if "--verify-only" in sys.argv:
        if digest(target / NEO_NAME) != NEO_SHA:
            raise ValueError("Neo4j checksum mismatch")
        manifest = (target / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        java = [line.split()[0] for line in manifest if line.endswith("  java21.tar.gz")]
        if len(java) != 1 or digest(target / "java21.tar.gz") != java[0]:
            raise ValueError("Java checksum mismatch")
        print("Offline archive checksums OK")
        return
    target.mkdir(parents=True, exist_ok=True)
    arch = {"x86_64": "x64", "aarch64": "aarch64"}.get(platform.machine())
    if platform.system() != "Linux" or arch is None:
        raise ValueError("Supported preparation host: Linux x86_64 or aarch64")
    download("https://dist.neo4j.org/" + NEO_NAME, target / NEO_NAME, NEO_SHA)
    # Fixed upstream release avoids dependency on Adoptium's live metadata API.
    name = "OpenJDK21U-jdk_" + arch + "_linux_hotspot_21.0.13_9.tar.gz"
    url = ("https://github.com/adoptium/temurin21-binaries/releases/download/"
           "jdk-21.0.13%2B9/" + name)
    with urllib.request.urlopen(url + ".sha256.txt", timeout=60) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("Insecure checksum redirect")
        fields = response.read(4096).decode("ascii").split()
    if not fields or not re.fullmatch(r"[a-f0-9]{64}", fields[0]):
        raise ValueError("Invalid upstream Java checksum")
    checksum = fields[0]
    download(url, target / "java21.tar.gz", checksum)
    (target / "SHA256SUMS").write_text(
        NEO_SHA + "  " + NEO_NAME + "\n" + checksum + "  java21.tar.gz\n",
        encoding="ascii")
    print("Verified Neo4j and Java archives ready.")


if __name__ == "__main__":
    main()
