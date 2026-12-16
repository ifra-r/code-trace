# demo_vulnapp

A tiny, deliberately insecure Python "portal" used to demo CodeTrace's security
analysis. It has no web framework on purpose: requests flow through plain
function calls (`serve` -> `handle_request` -> a handler -> a service), so the
call graph is easy to read.

Do not deploy this. Every vulnerability in it is on purpose.

| Function | Mistake |
|---|---|
| `run_ping` | shell command built from user input |
| `evaluate_formula` | `eval` on user input |
| `restore_session` | `pickle.loads` on user input |
| `find_users` | SQL built with string formatting |
| `extract_archive` | `tarfile.extractall` without checking member paths |
| `hash_password` | md5 used for passwords |
| `config.py` | hardcoded secret key |
| `read_user_file` | path traversal that Bandit does not detect |
| `ping_safely` | the safe version of `run_ping`, for contrast |
