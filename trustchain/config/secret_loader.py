"""Strict, corruption-aware Base64 and binary file loader for deployment secrets."""

from __future__ import annotations

import base64
import binascii
from pathlib import Path


def decode_b64_payload(text: str, source_name: str) -> bytes:
    """Decode Base64 text after stripping whitespace/BOM, failing loudly on truncation."""
    cleaned = "".join(text.lstrip("\ufeff").split())
    if not cleaned:
        raise ValueError(f"{source_name} Base64 payload is empty.")
    if len(cleaned) % 4 != 0:
        raise ValueError(
            f"{source_name} Base64 payload appears truncated or corrupted "
            f"(cleaned_len={len(cleaned)}, mod4={len(cleaned) % 4}, "
            f"head={cleaned[:8]!r}, tail={cleaned[-8:]!r}). "
            f"Re-upload the complete file without editor line truncation."
        )
    try:
        return base64.b64decode(cleaned, validate=True)
    except binascii.Error as exc:
        raise ValueError(
            f"{source_name} contains invalid Base64 characters or padding "
            f"(cleaned_len={len(cleaned)}, head={cleaned[:8]!r}, tail={cleaned[-8:]!r}): {exc}"
        ) from exc


def read_binary_or_b64_file(
    file_path: Path,
    source_name: str,
    binary_magic: tuple[bytes, ...] = (),
) -> bytes:
    """Read raw binary file or decode plaintext Base64 Secret File (e.g. Render /etc/secrets/*.b64)."""
    raw = file_path.read_bytes()
    if binary_magic and raw.startswith(binary_magic) and file_path.suffix.lower() not in {".b64", ".txt"}:
        return raw
    if file_path.suffix.lower() in {".b64", ".txt"} or (binary_magic and not raw.startswith(binary_magic)):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw
        return decode_b64_payload(text, source_name=f"{source_name} ({file_path})")
    return raw
