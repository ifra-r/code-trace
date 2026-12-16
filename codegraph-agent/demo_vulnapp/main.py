"""Entry point of the demo portal: maps a route to its handler."""

from handlers import (
    calc_handler,
    download_handler,
    login_handler,
    ping_handler,
    search_handler,
    session_handler,
    upload_handler,
)


def handle_request(route, params):
    if route == "/ping":
        return ping_handler(params)
    if route == "/calc":
        return calc_handler(params)
    if route == "/session":
        return session_handler(params)
    if route == "/search":
        return search_handler(params)
    if route == "/login":
        return login_handler(params)
    if route == "/upload":
        return upload_handler(params)
    if route == "/download":
        return download_handler(params)
    return "404"


def serve(route, params):
    return handle_request(route, params)
