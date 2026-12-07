import base64
import hashlib

from cryptography.fernet import Fernet


def resolve_fernet_key(
    idp_encryption_key: str | None,
    *,
    fallback_secret: str,
) -> bytes:
    """Return a valid 32-byte url-safe base64 Fernet key.

    Uses IDP_ENCRYPTION_KEY when configured, or deterministically derives one
    from fallback_secret when not explicitly set.
    """
    if idp_encryption_key and idp_encryption_key.strip():
        return idp_encryption_key.strip().encode()
    digest = hashlib.sha256(fallback_secret.encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, *, key: bytes | str) -> str:
    """Encrypt a plaintext secret using Fernet symmetric encryption."""
    key_bytes = key.encode() if isinstance(key, str) else key
    return Fernet(key_bytes).encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str, *, key: bytes | str) -> str:
    """Decrypt a Fernet-encrypted secret back to plaintext."""
    key_bytes = key.encode() if isinstance(key, str) else key
    return Fernet(key_bytes).decrypt(ciphertext.encode()).decode()
