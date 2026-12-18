import ipaddress
from urllib.parse import urlsplit


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan")


def normalize_browser_origin(value: str, *, local_only: bool = False) -> str:
    if len(value) > 500:
        raise ValueError("Website origins must be 500 characters or fewer.")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as error:
        raise ValueError("Enter a valid website origin.") from error

    host = (parsed.hostname or "").rstrip(".").lower()
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Enter an HTTP(S) origin without a path, query, or credentials.")

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        is_local = host in LOCAL_HOSTS
    else:
        is_local = address.is_loopback
        if not is_local and not address.is_global:
            raise ValueError("Private network origins are not supported.")

    if host.endswith(BLOCKED_SUFFIXES) or host in {"metadata", "metadata.google.internal"}:
        raise ValueError("Private network origins are not supported.")
    if local_only and not is_local:
        raise ValueError("Only localhost origins can be added to the local browser allowlist.")
    if is_local:
        if parsed.scheme != "http":
            raise ValueError("Local browser origins must use HTTP.")
        host = "localhost"
    elif parsed.scheme != "https":
        raise ValueError("Public credential origins must use HTTPS.")

    default_port = 80 if parsed.scheme == "http" else 443
    port_suffix = f":{port}" if port is not None and port != default_port else ""
    authority_host = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{authority_host}{port_suffix}"


def normalize_local_browser_origins(values: list[str]) -> list[str]:
    if len(values) > 20:
        raise ValueError("Add no more than 20 localhost origins.")
    normalized = [normalize_browser_origin(value, local_only=True) for value in values]
    return list(dict.fromkeys(normalized))
