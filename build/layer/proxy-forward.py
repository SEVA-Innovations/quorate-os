#!/usr/bin/env python3
"""Test helper for build/layer/test-in-containers.sh: relay LISTEN_ADDR:PORT -> TARGET_ADDR:PORT, so containers on
Docker's bridge (their own network namespace: ports 80/443 of their own) can reach a proxy that listens on the host's
loopback only. Runs until killed. Standard library only.

  proxy-forward.py 172.17.0.1 37379 127.0.0.1 37379
"""
import socket
import sys
import threading


def pipe(src: socket.socket, dst: socket.socket, done: threading.Semaphore) -> None:
    """One direction; at its end only that direction is closed (half-close), so the other keeps flowing."""
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    try:
        dst.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    if not done.acquire(blocking=False):      # the second direction to finish closes both sockets
        src.close()
        dst.close()


def main() -> None:
    listen_addr, listen_port, target_addr, target_port = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((listen_addr, listen_port))
    server.listen(64)
    while True:
        client, _ = server.accept()
        try:
            upstream = socket.create_connection((target_addr, target_port), timeout=30)
            upstream.settimeout(None)
        except OSError:
            client.close()
            continue
        done = threading.Semaphore(1)
        threading.Thread(target=pipe, args=(client, upstream, done), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, client, done), daemon=True).start()


if __name__ == "__main__":
    main()
