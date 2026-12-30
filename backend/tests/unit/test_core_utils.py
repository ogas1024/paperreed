from __future__ import annotations

import pytest
from cryptography.exceptions import InvalidTag

from paperreed.core.crypto import CredentialVault
from paperreed.core.logging import redact_sensitive_text
from paperreed.core.naming import canonicalize_arxiv_id, sanitize_filename_prefix
from paperreed.core.network import validate_outbound_url
from paperreed.core.storage import DomainError


def test_sanitize_filename_prefix_handles_unicode_and_reserved() -> None:
    assert sanitize_filename_prefix("  2025: FRBNet / Low-Light? ") == "2025-FRBNet-Low-Light"
    assert sanitize_filename_prefix("CON") == "untitled"
    assert sanitize_filename_prefix("...") == "untitled"
    long_zh = "低光图像增强频域分解网络研究" * 10
    truncated = sanitize_filename_prefix(long_zh, max_bytes=80)
    assert len(truncated.encode("utf-8")) <= 80


def test_canonicalize_arxiv_id_variants() -> None:
    assert canonicalize_arxiv_id("2303.08774") == "2303.08774"
    assert canonicalize_arxiv_id("2303.08774v3") == "2303.08774"
    assert canonicalize_arxiv_id("https://arxiv.org/abs/2303.08774v2") == "2303.08774"
    assert canonicalize_arxiv_id("https://arxiv.org/pdf/2303.08774.pdf") == "2303.08774"
    assert canonicalize_arxiv_id("arXiv:hep-th/9901001v1") == "hep-th/9901001"
    with pytest.raises(DomainError) as exc_info:
        canonicalize_arxiv_id("https://evil.example.com/malicious.pdf")
    assert exc_info.value.code == "INVALID_ARXIV_ID"


def test_validate_outbound_url_ssrf_guard() -> None:
    assert validate_outbound_url("https://api.openai.com/v1", allow_private=False).startswith(
        "https://"
    )
    with pytest.raises(DomainError) as exc_info:
        validate_outbound_url("http://127.0.0.1:8080/v1", allow_private=False)
    assert exc_info.value.code == "OUTBOUND_PRIVATE_DENIED"

    with pytest.raises(DomainError):
        validate_outbound_url("http://localhost:11434/v1", allow_private=False)

    assert (
        validate_outbound_url("http://127.0.0.1:11434/v1", allow_private=True)
        == "http://127.0.0.1:11434/v1"
    )


def test_credential_vault_aes_gcm_aad_binding() -> None:
    vault = CredentialVault("super-secret-master-key-for-testing")
    blob = vault.encrypt(user_id="user-1", slot="fast_llm", plaintext="sk-test-1234567890abcd")
    assert vault.decrypt(user_id="user-1", slot="fast_llm", blob=blob) == "sk-test-1234567890abcd"
    assert CredentialVault.mask("sk-test-1234567890abcd") == "sk-…abcd"
    with pytest.raises(InvalidTag):
        vault.decrypt(user_id="user-2", slot="fast_llm", blob=blob)


def test_log_redaction() -> None:
    raw = "Authorization: Bearer sk-abc123456789012345 url=https://x.com?api_key=secret123"
    redacted = redact_sensitive_text(raw)
    assert "sk-abc123456789012345" not in redacted
    assert "secret123" not in redacted
