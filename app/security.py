import base64
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import get_settings

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plain password using Argon2id."""
    return _ph.hash(password)


def verify_django_pbkdf2(password: str, encoded: str) -> bool:
    """Verify legacy Django pbkdf2_sha256$<iterations>$<salt>$<hash> passwords."""
    try:
        algorithm, iterations_str, salt, hash_b64 = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_str)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        )
        computed = base64.b64encode(dk).decode("ascii").strip()
        return hmac.compare_digest(computed, hash_b64.strip())
    except Exception:
        return False


def verify_password(password: str, stored_hash: str) -> tuple[bool, bool]:
    """Verify password against Argon2 or migrated Django PBKDF2 hash.

    Returns (is_valid, needs_rehash).
    """
    if not stored_hash:
        return False, False
    if stored_hash.startswith("pbkdf2_sha256$"):
        valid = verify_django_pbkdf2(password, stored_hash)
        return valid, valid
    try:
        valid = _ph.verify(stored_hash, password)
        return valid, _ph.check_needs_rehash(stored_hash)
    except (VerifyMismatchError, Exception):
        return False, False


def _get_serializer(salt: str) -> URLSafeTimedSerializer:
    settings = get_settings()
    return URLSafeTimedSerializer(settings.secret_key, salt=salt)


def make_activation_token(user_id: int, email: str) -> str:
    return _get_serializer("account-activate").dumps({"uid": user_id, "email": email})


def verify_activation_token(token: str, max_age: int = 86400 * 3) -> dict | None:
    try:
        return _get_serializer("account-activate").loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None


def make_password_reset_token(user_id: int, password_hash: str) -> str:
    # Include a short fingerprint of current password hash so token invalidates once changed
    pw_fp = hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]
    return _get_serializer("password-reset").dumps({"uid": user_id, "fp": pw_fp})


def verify_password_reset_token(
    token: str,
    current_password_hash: str | None = None,
    max_age: int = 3600 * 24,
) -> dict | None:
    try:
        data = _get_serializer("password-reset").loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if current_password_hash is not None:
        expected_fp = hashlib.sha256(current_password_hash.encode("utf-8")).hexdigest()[:16]
        if not hmac.compare_digest(data.get("fp", ""), expected_fp):
            return None
    return data


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf_token(session_token: str | None, submitted_token: str | None) -> bool:
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(session_token, submitted_token)
