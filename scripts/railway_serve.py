"""Serve an ASGI app on one dual-stack socket (IPv4 and IPv6) for Railway.

Railway's private network may route over IPv6 while health checks and the
public proxy may use IPv4. ``uvicorn --host ::`` creates an IPv6-only socket
(asyncio sets IPV6_V6ONLY), so this script builds the socket itself with
IPV6_V6ONLY off and hands it to uvicorn.

Usage: python scripts/railway_serve.py <module:app> <port>
"""

from __future__ import annotations

import socket
import sys

import uvicorn


def dual_stack_socket(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::", port))
    return sock


def main() -> None:
    app, port = sys.argv[1], int(sys.argv[2])
    server = uvicorn.Server(uvicorn.Config(app, proxy_headers=True, forwarded_allow_ips="*"))
    print(f"Serving {app} on [::]:{port} (IPv4 and IPv6)", flush=True)
    server.run(sockets=[dual_stack_socket(port)])


if __name__ == "__main__":
    main()
