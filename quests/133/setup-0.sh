set -euo pipefail
cd ~/quest
echo '{"links": ["uplink", "pods"], "foreign": "prune"}' > networkd.json
echo '{"192.0.2.0/24": ["uplink", "networkd"]}' > routes.json
cat > paths.py <<'DQ_SIM'
"""User-space replay. Run python3 -I paths.py in ~/quest for a read-only trace.
Use the reconcile argument to let the model CNI repopulate routes.json.
networkd.json selects managed links (uplink is required, pods optional) and
the foreign route policy (prune or preserve). These are teaching controls.
No command here changes a kernel route or starts a system service.
"""
import json
import socket
import sys
from pathlib import Path

UPLINK = {"192.0.2.0/24": ["uplink", "networkd"]}
PODS = {"198.51.100.11/32": ["pods", "cni"], "198.51.100.12/32": ["pods", "cni"]}


def load(name):
    path = Path(name)
    if not path.is_file() or path.stat().st_size > 8192:
        raise ValueError(name)
    return json.loads(path.read_bytes())


def networkd(table, cfg):
    """The service refreshes its own routes and may drop other owners' entries."""
    result = {}
    for prefix, route in table.items():
        link, owner = route
        if link in cfg["links"] and owner != "networkd" and cfg["foreign"] == "prune":
            continue
        result[prefix] = route
    return result | UPLINK


def exchange(table, peer):
    # The table gates a real loopback round trip. No model address is dialled.
    if table.get(peer) != PODS[peer]:
        return False
    payload = peer.encode()
    with socket.socket() as listener:
        listener.settimeout(1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with socket.create_connection(listener.getsockname(), timeout=1) as client:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(1)
                client.sendall(payload)
                data = conn.recv(len(payload), socket.MSG_WAITALL)
                if data != payload:
                    return False
                conn.sendall(b"ok")
                return client.recv(2, socket.MSG_WAITALL) == b"ok"


def trace(label, table):
    reached = sum(exchange(table, peer) for peer in PODS)
    print(f"{label} peers={reached}/2 routes={json.dumps(table, sort_keys=True)}")
    return reached == 2


def main():
    if (not Path("paths.py").is_file() or Path("paths.py").stat().st_size > 8192
            or Path("paths.py").read_bytes() != Path(__file__).read_bytes()):
        raise ValueError("workload")
    cfg = load("networkd.json")
    if (set(cfg) != {"links", "foreign"} or cfg["foreign"] not in ("prune", "preserve")
            or not isinstance(cfg["links"], list)
            or set(cfg["links"]) not in ({"uplink"}, {"uplink", "pods"})):
        raise ValueError("policy")
    table = load("routes.json")
    if not isinstance(table, dict):
        raise ValueError("table")
    mode = sys.argv[1] if len(sys.argv) > 1 else "show"
    if mode == "reconcile":
        Path("routes.json").write_text(json.dumps(table | PODS, indent=2) + "\n")
        return True

    boot = networkd({}, cfg) | PODS
    trace("boot:networkd->cni", boot)
    trace("restart:networkd", networkd(boot, cfg))
    current = table == boot
    reachable = trace("current", table)
    retained = True
    for event in (1, 2):
        table = networkd(table, cfg)
        retained &= table == boot
        reachable &= trace(f"event={event}", table)
    results = {"current": current, "retained": retained, "connectivity": reachable}
    return mode == "show" or results[mode]


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except Exception as error:
        sys.exit(f"Invalid route, policy or probe: {type(error).__name__}")
DQ_SIM
