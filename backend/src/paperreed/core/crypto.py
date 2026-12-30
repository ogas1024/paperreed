from __future__ import annotations

import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from paperreed.core.storage import DomainError


class CredentialVault:
    """AES-256-GCM vault binding each API key ciphertext to (user_id, slot)."""

    def __init__(self, master_key: str) -> None:
        if not master_key:
            raise DomainError("VAULT_UNCONFIGURED", "APP_MASTER_KEY is required", status_code=500)
        self._key = hashlib.sha256(master_key.encode("utf-8")).digest()
        self._aead = AESGCM(self._key)

    @staticmethod
    def _aad(user_id: str, slot: str) -> bytes:
        return f"{user_id}|{slot}".encode()

    def encrypt(self, *, user_id: str, slot: str, plaintext: str) -> bytes:
        nonce = os.urandom(12)
        ciphertext = self._aead.encrypt(nonce, plaintext.encode("utf-8"), self._aad(user_id, slot))
        return nonce + ciphertext

    def decrypt(self, *, user_id: str, slot: str, blob: bytes) -> str:
        if len(blob) <= 12:
            raise DomainError("VAULT_CORRUPT", "Ciphertext too short", status_code=500)
        nonce, ciphertext = blob[:12], blob[12:]
        raw = self._aead.decrypt(nonce, ciphertext, self._aad(user_id, slot))
        return raw.decode("utf-8")

    @staticmethod
    def mask(plaintext: str) -> str:
        if len(plaintext) <= 8:
            return "****"
        return f"{plaintext[:3]}…{plaintext[-4:]}"
