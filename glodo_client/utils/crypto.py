"""
Authentication for Glodo Cloud requests.

The server encrypts every request with AES-GCM, using a shared secret
configured in odoo.conf.
"""

import base64
import json
import logging
import time
from functools import wraps
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from werkzeug.exceptions import BadRequest, Forbidden

from odoo.http import request
from odoo.tools import config

_logger = logging.getLogger(__name__)

TOKEN_TTL = 60  # seconds


def get_client_config() -> tuple[str | None, bytes | None]:
    """
    Get the client's instance ID and shared secret from config.

    Config keys in odoo.conf:
        glodo_cloud_instance_id: Unique instance identifier
        glodo_cloud_shared_secret: Base64-encoded AES-256 key

    Returns:
        Tuple of (instance_id, shared_secret) or (None, None) if not configured
    """
    instance_id = config.get("glodo_cloud_instance_id")
    secret_b64 = config.get("glodo_cloud_shared_secret")

    if not instance_id or not secret_b64:
        return None, None

    try:
        return instance_id, base64.b64decode(secret_b64)
    except ValueError:
        _logger.error("Invalid glodo_cloud_shared_secret in config")
        return None, None


def _get_encrypted_data() -> dict[str, str]:
    """Read iv/ciphertext from form parameters (become) or the JSON body."""
    data = request.params
    if "iv" not in data:
        try:
            data = request.get_json_data()
        except ValueError:
            data = None
    if not isinstance(data, dict) or not data.get("iv") or not data.get("ciphertext"):
        raise BadRequest("Missing encryption fields (iv, ciphertext)")
    return data


def _decrypt(shared_secret: bytes, encrypted_data: dict[str, str]) -> dict[str, Any]:
    """Decrypt a payload and check its timestamp."""
    if len(shared_secret) != 32:
        _logger.warning("Glodo Cloud request rejected: shared secret is not 32 bytes")
        raise BadRequest("Cryptographic error")

    try:
        plaintext = AESGCM(shared_secret).decrypt(
            base64.b64decode(encrypted_data["iv"]),
            base64.b64decode(encrypted_data["ciphertext"]),
            None,
        )
        payload = json.loads(plaintext)
        age = int(time.time()) - int(payload["ts"])
    except (InvalidTag, KeyError, TypeError, ValueError) as e:
        _logger.warning("Glodo Cloud request rejected: auth failed - %r", e)
        raise Forbidden("Authentication failed") from e

    if age > TOKEN_TTL:
        _logger.warning("Glodo Cloud request rejected: token is %s seconds old", age)
        raise BadRequest("Request token has expired")

    return payload


def glodo_authenticated(func):
    """
    Decorator for controllers that require Glodo Cloud authentication.

    Verifies the request is encrypted with the correct shared secret and is
    recent, then exposes the decrypted payload as ``request.glodo_payload``.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        _instance_id, shared_secret = get_client_config()
        if not shared_secret:
            _logger.warning("Glodo Cloud request rejected: not configured")
            raise Forbidden("This instance is not configured for Glodo Cloud")

        request.glodo_payload = _decrypt(shared_secret, _get_encrypted_data())
        return func(*args, **kwargs)

    return wrapper
