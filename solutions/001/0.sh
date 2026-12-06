set -euo pipefail
cd ~/quest
image=$(jq -er .image release-manifest.json)
sed -i "s|image: signalrail-missing:0.0.0|image: $image|; s/imagePullPolicy: Always/imagePullPolicy: Never/" deployment.yaml
kubectl apply -f deployment.yaml
kubectl rollout status deployment/relay --timeout=90s
