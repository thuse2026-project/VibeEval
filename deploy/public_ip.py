"""Render an IP-only Nginx site for the existing R2 service. Never edits /etc."""

import argparse
from ipaddress import IPv4Address


def render(address, port, challenge_only=False):
    ip = IPv4Address(address)
    if not ip.is_global or ip.is_multicast or not 1 <= port <= 65535 or port in (80, 443):
        raise ValueError("Use a public unicast IPv4 address and a separate local R2 port")
    fallback = "return 404;" if challenge_only else f"return 308 https://{ip}$request_uri;"
    http = f"""server {{
    listen 80;
    server_name {ip};
    location ^~ /.well-known/acme-challenge/ {{ root /var/www/vibeeval-acme; }}
    location / {{ {fallback} }}
}}
"""
    if challenge_only:
        return http
    return http + f"""
map $http_upgrade $vibeeval_connection {{
    default upgrade;
    '' close;
}}
server {{
    listen 443 ssl default_server;
    server_name {ip};
    if ($host != "{ip}") {{ return 421; }}
    ssl_certificate /etc/letsencrypt/live/vibeeval-ip/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/vibeeval-ip/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 8m;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy same-origin always;
    location ~ ^/(docs|redoc|openapi[.]json|r2-preview)(/|$) {{ return 404; }}
    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;
        proxy_set_header Host {ip};
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $vibeeval_connection;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }}
}}
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip")
    parser.add_argument("port", type=int)
    parser.add_argument("--challenge-only", action="store_true")
    args = parser.parse_args()
    print(render(args.ip, args.port, args.challenge_only), end="")
