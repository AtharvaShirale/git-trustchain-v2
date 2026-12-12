"""Pack and restore the synthetic V4 demo baseline for deployment."""

import argparse
import base64
import os
import secrets
import shutil
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

ROOT = Path(__file__).resolve().parent
LEDGER = "data/experiment.sqlite3"
ASSETS = (
    LEDGER,
    "data/private/validator_properties.xlsx",
    "models/trustchain_v4.joblib",
    "data/training/manifest.json",
    *(f"data/training/train_{i:02}.parquet" for i in range(1, 6)),
)
MAGIC = b"trustchain-v4-demo\x01"
LIMIT = 250 * 1024 * 1024
CHUNK = 1024 * 1024


def check_baseline(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite demo seed integrity check failed")
        phases = db.execute("SELECT phase, COUNT(*), MAX(id) FROM rounds GROUP BY phase").fetchall()
        if phases != [("warmup", 10_000, 10_000)]:
            raise ValueError("Demo seed must contain only the existing 10,000 warm-up rounds")
        if db.execute("SELECT id FROM checkpoint WHERE slot=1").fetchone() != (10_000,):
            raise ValueError("Demo seed is missing its warmed checkpoint")


def pack(baseline, output, key_file):
    check_baseline(baseline)
    key = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    with tempfile.TemporaryFile() as archive:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=3) as zipped:
            for name in ASSETS:
                zipped.write(baseline if name == LEDGER else ROOT / name, name)
        archive.seek(0)
        encrypt = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encrypt.authenticate_additional_data(MAGIC)
        with output.open("xb") as encrypted:
            encrypted.write(MAGIC + nonce)
            while data := archive.read(CHUNK):
                encrypted.write(encrypt.update(data))
            encrypted.write(encrypt.finalize())
            encrypted.write(encrypt.tag)
    descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as key_handle:
        key_handle.write(base64.urlsafe_b64encode(key) + b"\n")


def restore(source, destination, key):
    key = base64.b64decode(key, altchars=b"-_", validate=True)
    source.seek(0, os.SEEK_END)
    remaining = source.tell() - len(MAGIC) - 12 - 16
    if remaining <= 0 or remaining > LIMIT:
        raise ValueError("Invalid demo bundle size")
    source.seek(-16, os.SEEK_END)
    tag = source.read(16)
    source.seek(0)
    if source.read(len(MAGIC)) != MAGIC:
        raise ValueError("Unsupported demo bundle format")
    decrypt = Cipher(algorithms.AES(key), modes.GCM(source.read(12), tag)).decryptor()
    decrypt.authenticate_additional_data(MAGIC)
    with tempfile.TemporaryFile() as archive:
        while remaining:
            length = min(remaining, CHUNK)
            data = source.read(length)
            if len(data) != length:
                raise ValueError("Incomplete demo bundle")
            archive.write(decrypt.update(data))
            remaining -= length
        archive.write(decrypt.finalize())
        archive.seek(0)
        with ZipFile(archive) as zipped, tempfile.TemporaryDirectory(dir=destination) as directory:
            entries = zipped.infolist()
            if sorted(item.filename for item in entries) != sorted(ASSETS) or sum(item.file_size for item in entries) > LIMIT:
                raise ValueError("Unexpected demo bundle contents")
            extracted = Path(directory)
            for name in ASSETS:
                target = extracted / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(name) as member, target.open("wb") as file:
                    shutil.copyfileobj(member, file, CHUNK)
            check_baseline(extracted / LEDGER)
            ledger = Path(os.environ.get("EDI_DATABASE", destination / LEDGER))
            for name in ASSETS:
                target = ledger if name == LEDGER else destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if name != LEDGER:
                    os.replace(extracted / name, target)
                elif not target.exists():
                    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as file:
                        staged = Path(file.name)
                    try:
                        shutil.copyfile(extracted / name, staged)
                        os.replace(staged, target)
                    finally:
                        staged.unlink(missing_ok=True)


def fetch(destination):
    url = os.environ["TRUSTCHAIN_DEMO_ASSET_URL"]
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "github.com" or not parsed.path.startswith(
        "/AtharvaShirale/git-trustchain-v2/releases/download/"
    ):
        raise ValueError("Expected an HTTPS asset URL from the TrustChain GitHub repository")
    key = os.environ["TRUSTCHAIN_DEMO_ASSET_KEY"]
    with urlopen(url, timeout=60) as response, tempfile.TemporaryFile() as source:
        while data := response.read(CHUNK):
            if source.tell() + len(data) > LIMIT:
                raise ValueError("Demo asset exceeds the size limit")
            source.write(data)
        restore(source, destination, key)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    packer = commands.add_parser("pack")
    packer.add_argument("baseline", type=Path)
    packer.add_argument("output", type=Path)
    packer.add_argument("key_file", type=Path)
    commands.add_parser("fetch")
    args = parser.parse_args()
    if args.command == "pack":
        pack(args.baseline, args.output, args.key_file)
    else:
        try:
            fetch(ROOT)
        except Exception as error:
            raise SystemExit(f"Unable to restore demo runtime files ({type(error).__name__}).") from None


if __name__ == "__main__":
    main()
