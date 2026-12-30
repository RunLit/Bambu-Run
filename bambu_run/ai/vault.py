"""
Encrypts the API keys of AI services in the database, with the secret key of the project.

A copy of the database alone doesn't give the keys away. Somebody who also has the settings can read them.
"""

import base64
import hashlib

from django.conf import settings

from . import ServiceError

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # only the chat needs it, see the "chat" extra
    Fernet = None

IS_AVAILABLE = Fernet is not None


def encrypt(key: str) -> str:
    return _get_cipher().encrypt(key.encode()).decode() if key else ""


def decrypt(encrypted_key: str) -> str:
    """
    Return the key.

    :raises ServiceError: when the secret key of the project has changed since
    """
    if not encrypted_key:
        return ""
    try:
        return _get_cipher().decrypt(encrypted_key.encode()).decode()
    except InvalidToken:
        raise ServiceError("The saved API key can't be read any more. Enter it again on the Settings page.") from None


def _get_cipher() -> "Fernet":
    secret = hashlib.sha256(b"bambu-run ai keys" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(secret))
