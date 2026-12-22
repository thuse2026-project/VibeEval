"""Print one nginx include to stdout. No installation or network access."""

import argparse
import ipaddress
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent


def render(host, port, site):
    if not 1 <= port <= 65535 or port in {80, 18120}:
        raise ValueError("Choose a distinct TLS port")
    try:
        host = str(ipaddress.IPv4Address(host))
    except ValueError:
        labels = host.lower().split(".")
        if (len(host) > 253 or len(labels) < 2 or labels[-1].isdigit()
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in labels)):
            raise ValueError("Expected IPv4 or DNS name") from None
        host = host.lower()
    authority = host if port == 443 else f"{host}:{port}"
    if site == "origin":
        return f"VE_PUBLIC_ORIGIN=https://{authority}"
    if site not in {"http", "https"}:
        raise ValueError("Invalid site")
    source = (HERE / f"{site}.conf").read_text()
    return (source.replace("listen 443 ssl;", f"listen {port} ssl;")
            .replace("https://192.0.2.10", f"https://{authority}")
            .replace("192.0.2.10", host))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=["https", "http", "origin"])
    parser.add_argument("host")
    parser.add_argument("--port", type=int, default=443)
    args = parser.parse_args()
    print(render(args.host, args.port, args.site))
