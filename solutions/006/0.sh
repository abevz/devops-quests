set -euo pipefail
cd ~/quest
sed -i '/must_run = false/d; s/ROLE=standby/ROLE=active/; s/\["sh", "-c", "echo boot"\]/["sleep", "36000"]/' main.tf
tofu apply -auto-approve -input=false -no-color
