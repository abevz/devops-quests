set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
tofu state list | grep -Fx docker_container.worker >/dev/null || {
  code=$?
  printf '%s\n' 'OpenTofu tracks docker_container.worker: ✗ [DQ:condition_0]' >&2
  exit "$code"
}
)
[ $? -eq 0 ] || failed=1
(
set -e
docker inspect rail-worker | jq -e '.[0] | .State.Running and (.Config.Env | index("ROLE=active") != null)' >/dev/null || {
  printf '%s\n' 'Check runtime and ROLE: ✗ [DQ:condition_1]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
(
set -e
tofu plan -input=false -detailed-exitcode -no-color >/dev/null || {
  code=$?
  printf '%s\n' 'OpenTofu detailed plan exits with 0: ✗ [DQ:condition_2]' >&2
  exit "$code"
}
)
[ $? -eq 0 ] || failed=1
exit "$failed"
