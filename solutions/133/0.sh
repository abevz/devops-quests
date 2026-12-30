set -euo pipefail
cd ~/quest
echo '{"links": ["uplink", "pods"], "foreign": "preserve"}' > networkd.json
python3 -I paths.py reconcile
