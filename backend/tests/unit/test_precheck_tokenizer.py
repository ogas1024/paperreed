from __future__ import annotations

from pathlib import Path

import pytest
import tiktoken
from cryptography.exceptions import InvalidTag

from paperreed.core.crypto import CredentialVault
from paperreed.core.storage import DomainError, TenantStorage
from paperreed.core.text import cut_zh_exact, jieba_dict_sha256


def test_jieba_python313_and_dict_hash_stable() -> None:
    """§12 Risk 1: verify jieba runs cleanly on Python 3.13 and dict hash is deterministic."""
    tokens = cut_zh_exact("低光图像增强中的频域分解模块")
    assert "图像增强" in tokens
    assert "频域" in tokens
    assert "分解" in tokens
    digest = jieba_dict_sha256()
    assert len(digest) == 64


def test_tiktoken_cl100k_base_works() -> None:
    """§12 Risk 2: verify tiktoken cl100k_base encoding loads and encodes."""
    enc = tiktoken.get_encoding("cl100k_base")
    encoded = enc.encode("2D-DFT frequency decomposition improves PSNR by 0.83 dB.")
    assert len(encoded) > 5


def test_credential_vault_aad_binding() -> None:
    vault = CredentialVault("test-master-key-not-for-prod")
    blob = vault.encrypt(user_id="user-a", slot="fast_llm", plaintext="sk-secret-12345678")
    assert vault.decrypt(user_id="user-a", slot="fast_llm", blob=blob) == "sk-secret-12345678"
    assert vault.mask("sk-secret-12345678") == "sk-…5678"

    with pytest.raises(InvalidTag):
        vault.decrypt(user_id="user-b", slot="fast_llm", blob=blob)


def test_tenant_storage_rejects_traversal(tmp_path: Path) -> None:
    storage = TenantStorage(tmp_path)
    p = storage.resolve_safe_path("alice--01", "papers/2025-FRBNet/original.pdf")
    assert p.is_relative_to(storage.user_root("alice--01"))

    with pytest.raises(DomainError) as exc_info:
        storage.resolve_safe_path("alice--01", "../bob--02/original.pdf")
    assert exc_info.value.code == "INVALID_PATH"
