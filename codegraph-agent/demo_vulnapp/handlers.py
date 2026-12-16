"""Request handlers: parse the request, call a service, return the result."""

from services import (
    authenticate,
    evaluate_formula,
    extract_archive,
    find_users,
    read_user_file,
    restore_session,
    run_ping,
)


def ping_handler(params):
    return run_ping(params["host"])


def calc_handler(params):
    return evaluate_formula(params["expr"])


def session_handler(params):
    return restore_session(params["cookie"])


def search_handler(params):
    return find_users(params["name"])


def login_handler(params):
    return authenticate(params["user"], params["password"])


def upload_handler(params):
    return extract_archive(params["archive"])


def download_handler(params):
    return read_user_file(params["name"])
