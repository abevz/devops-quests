set -euo pipefail
cd ~/quest
echo '{"scope": "assigned", "shards": 8, "period": 1}' > collector.json
rm -f pause
