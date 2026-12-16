"""Small helpers shared by the services."""

import hashlib


def hash_password(password):
    # md5 is not a safe way to store passwords
    return hashlib.md5(password.encode()).hexdigest()


def normalize_host(host):
    return host.strip().lower()
