set -euo pipefail
cd ~/quest
echo '{"scope": "full", "shards": 8, "period": 1}' > collector.json
cat > fleet.py <<'DQ_SIM'
"""Offline replay: python3 -I fleet.py in ~/quest. No cluster credentials or traffic.
Each replay stops after at most 4 ticks per cluster, up to 8 LIST calls per tick.
A rejected LIST ends the batch immediately. A service failure stops the replay.
The API admits 16 object reads per tick. Endpoint discovery and rollback each
need one spare read. A local file named pause stops collection without the API.
Edit collector.json locally, then remove pause to resume on the next replay.

shards (1..8): split nodes across at most this many collectors
scope (full/assigned): fetch all nodes or just a collector's own nodes
period (1..4): ticks between collections
"""
import json
import sys
from pathlib import Path


def settings():
    for name in ("fleet.py", "collector.json"):
        path = Path(name)
        if not path.is_file() or path.stat().st_size > 8192:
            raise ValueError(name)
    if Path("fleet.py").read_bytes() != Path(__file__).read_bytes():
        raise ValueError("workload")
    cfg = json.loads(Path("collector.json").read_bytes())
    if (set(cfg) != {"scope", "shards", "period"} or cfg["scope"] not in ("full", "assigned")
            or type(cfg["shards"]) is not int or not 1 <= cfg["shards"] <= 8
            or type(cfg["period"]) is not int or not 1 <= cfg["period"] <= 4):
        raise ValueError("settings")
    return cfg


class Api:
    def __init__(self, nodes, tick):
        self.available = 16
        self.rejected = self.calls = self.demand = 0
        self.samples = {node: (node, tick) for node in nodes}
        self.endpoint = "blue" if tick <= 2 else "green"

    def admit(self, cost):
        if cost > self.available:
            self.rejected += 1
            return False
        self.available -= cost
        return True

    def list_nodes(self, selection):
        self.calls += 1
        self.demand += len(selection)
        if not self.admit(len(selection)):
            return {}
        return {node: self.samples[node] for node in selection}


def replay(size, cfg, paused):
    nodes = list(range(size))
    cached = "blue"
    shards = min(size, cfg["shards"])
    for tick in range(1, 5):
        api = Api(nodes, tick)
        received = {}
        planned = 0
        if not paused and (tick - 1) % cfg["period"] == 0:
            planned = size * shards if cfg["scope"] == "full" else size
            for index in range(shards):
                owned = nodes[index::shards]
                rows = api.list_nodes(nodes if cfg["scope"] == "full" else owned)
                if api.rejected:
                    break
                received.update((node, rows[node]) for node in owned if node in rows)
        # A cached address works through tick 2. Subsequent requests need discovery.
        if tick > 2:
            cached = api.endpoint if api.admit(1) else None
        service = cached == api.endpoint
        rollback = api.admit(1)
        print(f"nodes={size} tick={tick} planned={planned} telemetry.LIST={api.calls} cost={api.demand}/16 "
              f"rejected={api.rejected} samples={len(received)}/{size} "
              f"address={cached or 'unknown'} service={int(service)} rollback={int(rollback)}")
        yield {"service": service, "samples": received == api.samples,
               "control": rollback and api.rejected == 0}


def main():
    cfg = settings()
    paused = Path("pause").exists()
    results = []
    for size in (2, 8):
        for row in replay(size, cfg, paused):
            results.append(row)
            if not row["service"]:
                print("stopped: discovery failed")
                return False if len(sys.argv) > 1 else True
    print("stopped")
    if len(sys.argv) > 1:
        return all(row[sys.argv[1]] for row in results)
    return True


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except Exception as error:
        sys.exit(f"Invalid workload, policy or probe: {type(error).__name__}")
DQ_SIM
