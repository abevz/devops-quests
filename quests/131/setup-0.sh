set -euo pipefail
cd ~/quest
printf '%s\n' desk-{1..8} > clients.txt
echo '{"waves": 3}' > load.json
echo '{"attempts": 3, "reuse": 1, "capacity": 12}' > policy.json
cat > burst.py <<'DQ_SIM'
"""One bounded run. Policy: attempts per item (1..3), uses per DNS answer
(1..8, expires at the wave boundary), DNS capacity per wave (1..24).
Run from ~/quest with python3 -I burst.py. Only policy.json is adjustable.
"""
import json
import socket
import struct
import sys
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

LOCAL = "127.0.0.1"
CLIENTS = [f"desk-{i}" for i in range(1, 9)]
QUESTION = b"\x06offers\x04test\0\0\1\0\1"
ANSWER = struct.pack("!HHHIH4s", 0xc00c, 1, 1, 1, 4, socket.inet_aton(LOCAL))


def read(name):
    path = Path(name)
    if not path.is_file() or path.stat().st_size > 8192:
        raise ValueError(name)
    return path.read_bytes()


def policy():
    if (read("burst.py") != Path(__file__).read_bytes()
            or read("clients.txt").decode().splitlines() != CLIENTS
            or json.loads(read("load.json")) != {"waves": 3}):
        raise ValueError("workload")
    cfg = json.loads(read("policy.json"))
    limits = {"attempts": 3, "reuse": 8, "capacity": 24}
    if cfg.keys() != limits.keys() or any(
        type(cfg[k]) is not int or not 1 <= cfg[k] <= limit for k, limit in limits.items()
    ):
        raise ValueError("policy")
    return cfg


def resolve(server, client, count, capacity):
    # A single outstanding UDP query. A fixed per-wave budget models exhaustion.
    query = struct.pack("!6H", count, 0x0100, 1, 0, 0, 0) + QUESTION
    client.sendto(query, server.getsockname())
    packet, peer = server.recvfrom(512)
    if packet != query or peer != client.getsockname():
        raise ValueError("query")
    ok = count <= capacity
    header = struct.pack("!6H", count, 0x8180 if ok else 0x8182, 1, int(ok), 0, 0)
    server.sendto(header + QUESTION + (ANSWER if ok else b""), peer)
    reply, source = client.recvfrom(512)
    if source != server.getsockname() or reply != header + QUESTION + ANSWER:
        return None
    return socket.inet_ntoa(reply[-4:])


class Offers(BaseHTTPRequestHandler):
    def do_GET(self):
        desk, attempt = self.path.strip("/").split("/")
        missing = desk in CLIENTS[:6] and int(attempt) < 3
        self.send_response(404 if missing else 200)
        self.end_headers()
        if not missing:
            self.wfile.write(b"offer")

    def log_message(self, *args):
        pass


def wave(cfg, server, client, port):
    queries = errors = retries = missing = delivered = fresh = remaining = 0
    for desk in CLIENTS:
        for attempt in range(1, cfg["attempts"] + 1):
            retries += int(attempt > 1)
            if not remaining:
                queries += 1
                ip = resolve(server, client, queries, cfg["capacity"])
                if not ip:
                    errors += 1
                    continue
                remaining = cfg["reuse"]
            remaining -= 1
            conn = HTTPConnection(ip, port, timeout=1)
            try:
                conn.request("GET", f"/{desk}/{attempt}")
                response = conn.getresponse()
                if response.status == 200 and response.read() == b"offer":
                    delivered += 1
                    fresh += 1
                    break
                if response.status == 404:
                    missing += 1
                    if attempt == cfg["attempts"]:
                        delivered += 1  # the catalog is usable without an optional offer
            finally:
                conn.close()
    print(f"app={delivered}/8 fresh={fresh} http404={missing} retries={retries} "
          f"dns={queries} servfail={errors}")
    return {"application": delivered == 8 and fresh >= 2, "retries": retries == 0,
            "dns": 1 <= queries <= 4 and errors == 0}


def run():
    cfg = policy()
    with socket.socket(type=socket.SOCK_DGRAM) as dns, socket.socket(type=socket.SOCK_DGRAM) as client, \
            HTTPServer((LOCAL, 0), Offers) as api:
        for sock in (dns, client):
            sock.bind((LOCAL, 0))
            sock.settimeout(1)
        Thread(target=api.serve_forever, args=(0.02,), daemon=True).start()
        try:
            results = [wave(cfg, dns, client, api.server_port) for _ in range(3)]
        finally:
            api.shutdown()
    if len(sys.argv) > 1:
        return all(row[sys.argv[1]] for row in results)
    return True


if __name__ == "__main__":
    try:
        sys.exit(0 if run() else 1)
    except Exception as error:
        sys.exit(f"Invalid workload, policy or probe: {type(error).__name__}")
DQ_SIM
