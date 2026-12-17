"""Password hashing with the Python standard library (no extra install).

Passwords are never stored as they are, only as a hash:
    "pbkdf2_sha256$<iterations>$<salt>$<hash>"
"""

import hashlib
import hmac
import secrets

ITERATIONS = 200_000


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, stored):
    try:
        algorithm, iterations, salt, expected = stored.split("$")
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)
