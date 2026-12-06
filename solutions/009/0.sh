set -euo pipefail
cd ~/quest
sed -i 's/content = "standby/content = "north-active/' main.tf
tofu apply -auto-approve -input=false -no-color
