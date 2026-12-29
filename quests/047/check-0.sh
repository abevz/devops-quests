set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
failed=0
original=/run/dq/facts/0/original-addresses
if ! test -s "$original" || ! current=$(tofu state list 2>/dev/null | sort) ||
   ! diff -q <(printf '%s\n' "$current") <(sort "$original") >/dev/null 2>&1; then
  printf '%s\n' 'tofu state list = original-addresses: ✗ [DQ:condition_0]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
(
set -e
failed=0
if ! tofu output -json ids 2>/dev/null | jq -e --slurpfile old /run/dq/facts/0/original-ids.json '. == $old[0]' >/dev/null 2>&1; then
  printf '%s\n' 'tofu output -json ids = original-ids.json: ✗ [DQ:condition_1]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
(
set -e
failed=0
if ! test "$(cat north.txt 2>/dev/null)" = north-47; then
  printf '%s\n' 'north.txt = north-47: ✗ [DQ:condition_2]'
  failed=1
fi
if ! test "$(cat depot.txt 2>/dev/null)" = depot-47; then
  printf '%s\n' 'depot.txt = depot-47: ✗ [DQ:condition_3]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
(
set -e
failed=0
if ! tofu output -json contracts 2>/dev/null | jq -e '.station.release==2' >/dev/null 2>&1; then
  printf '%s\n' 'contracts.station.release = 2: ✗ [DQ:condition_4]'
  failed=1
fi
if ! tofu output -json contracts 2>/dev/null | jq -e --arg checksum "$(sha256sum north.txt 2>/dev/null | cut -d' ' -f1)" '.station.checksum==$checksum' >/dev/null 2>&1; then
  printf '%s\n' 'contracts.station.checksum = sha256(north.txt): ✗ [DQ:condition_5]'
  failed=1
fi
if ! tofu output -json contracts 2>/dev/null | jq -e '.depot.release==1' >/dev/null 2>&1; then
  printf '%s\n' 'contracts.depot.release = 1: ✗ [DQ:condition_6]'
  failed=1
fi
if ! jq -e --arg checksum "$(sha256sum north.txt 2>/dev/null | cut -d' ' -f1)" '.planned_values.outputs.contracts.value.station | .release==2 and .checksum==$checksum' upgrade-plan.json >/dev/null 2>&1; then
  printf '%s\n' 'Saved station contract must report release 2 and the current file checksum: ✗ [DQ:condition_7]'
  failed=1
fi
if ! jq -e '.planned_values.outputs.contracts.value.depot.release==1' upgrade-plan.json >/dev/null 2>&1; then
  printf '%s\n' 'Saved depot contract must retain release 1: ✗ [DQ:condition_8]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
(
set -e
failed=0
if ! jq -e --rawfile original /run/dq/facts/0/original-addresses '
  ($original | split("\n") | map(select(length > 0)) | sort) as $addresses |
  .resource_changes |
  type == "array" and length > 0 and
  (map(.address) | sort) == $addresses and
  all(.[]; .change.actions == ["no-op"])
' upgrade-plan.json >/dev/null 2>&1; then
  printf '%s\n' 'The saved plan must retain every original resource with no-op: ✗ [DQ:condition_9]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
(
set -e
failed=0
if ! tofu plan -input=false -detailed-exitcode -no-color >/dev/null 2>&1; then
  printf '%s\n' 'tofu plan -input=false -detailed-exitcode -no-color → 0: ✗ [DQ:condition_10]'
  failed=1
fi
exit "$failed"
)
[ $? -eq 0 ] || failed=1
exit "$failed"
