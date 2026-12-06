"""
Password hashing (Member 4).

Passwords are never stored. We store a random salt and the PBKDF2-SHA256 hash
of (salt + password). To check a login we hash the typed password with the
same salt and compare. The salt means two users with the same password get
different hashes; the many iterations make guessing slow for an attacker.
"""
import hashlib
import hmac
import os

ITERATIONS = 100_000


def hash_password(password, salt=None):
    """Returns (salt_hex, hash_hex)."""
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return salt.hex(), digest.hex()


def check_password(password, salt_hex, hash_hex):
    _, attempt = hash_password(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(attempt, hash_hex)   # constant-time comparison
