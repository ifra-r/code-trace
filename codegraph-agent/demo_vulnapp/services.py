"""Business logic for the demo portal. Every function here is reachable from
a request handler, and several of them contain classic security mistakes."""

import base64
import os
import pickle
import sqlite3
import subprocess
import tarfile

from config import DB_PATH, UPLOAD_DIR
from utils import hash_password, normalize_host

USERS = {"admin": "0192023a7bbd73250516f069df18b500"}  # md5 of "admin123"


def run_ping(host):
    host = normalize_host(host)
    return subprocess.check_output("ping -c 1 " + host, shell=True)


def evaluate_formula(expr):
    return eval(expr)


def restore_session(blob):
    return pickle.loads(base64.b64decode(blob))


def find_users(name):
    conn = sqlite3.connect(DB_PATH)
    query = "SELECT id, name FROM users WHERE name = '%s'" % name
    return conn.execute(query).fetchall()


def authenticate(user, password):
    return USERS.get(user) == hash_password(password)


def extract_archive(archive_path):
    with tarfile.open(archive_path) as tar:
        tar.extractall(UPLOAD_DIR)


def read_user_file(name):
    # path traversal: "../../etc/passwd" escapes UPLOAD_DIR.
    # Bandit has no rule for this, so it will NOT be reported.
    with open(os.path.join(UPLOAD_DIR, name)) as handle:
        return handle.read()


def ping_safely(host):
    # the safe version: no shell, host passed as a list argument
    return subprocess.check_output(["ping", "-c", "1", normalize_host(host)])
