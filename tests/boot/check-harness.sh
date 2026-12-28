#!/usr/bin/env bash
# Prove the boot harness against FIXTURE media (never Ferox): good media must pass, and each broken
# one must fail for its own reason, followed by a clean rerun of the unchanged good medium.
#
#   check-harness.sh OUTDIR [tcg|kvm]
set -euo pipefail

out=${1:?usage: check-harness.sh OUTDIR [tcg|kvm]}
accel=${2:-tcg}
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"
export FEROX_FIXTURE_CACHE=${FEROX_FIXTURE_CACHE:-$out/cache}
bad=0

for variant in shell noisy imposter login banner echo stall panic; do
  "$here/make-fixture.sh" "$out/$variant.iso" "$variant"
done
digest=$(sha256sum < "$out/shell.iso")
for made in "$out"/*.lineage.json; do echo "LINEAGE $(python3 -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$made")"; done
# The kernel starts, but the end of the medium, with part of the files on it, is gone.
head -c 8M "$out/shell.iso" > "$out/truncated.iso"
printf 'fixture\n' > "$out/password.txt"
printf 'wrong\n' > "$out/wrong-password.txt"

# check NAME EXIT-STATUS REGEX BOOT_TEST-ARGUMENTS...   REGEX must match the receipt's result.
check() {
  local name=$1 want=$2 regex=$3 got=0 start=$SECONDS result
  shift 3
  python3 "$here/boot_test.py" --accel "$accel" --memory 512 --subject-kind fixture \
    --out "$out/$name" "$@" > "$out/$name.log" 2>&1 || got=$?
  result=$(python3 -c 'import json, sys; o = json.load(open(sys.argv[1]))["observation"]
print(o["result"], o.get("rationale", ""))' "$out/$name/receipt.json" 2>/dev/null) || result="no receipt"
  if [[ $got == "$want" && $result =~ $regex ]] \
    && python3 "$here/../../scripts/validate-verification-receipt.py" "$out/$name/receipt.json" > /dev/null; then
    printf 'ok      %-16s exit %s  %4s s\n' "$name" "$got" "$((SECONDS - start))"
  else
    printf 'WRONG   %-16s exit %s, wanted %s and /%s/\n%s\n' "$name" "$got" "$want" "$regex" "$result"
    bad=1
  fi
}

pass='^Interactive shell proven'
for firmware in bios uefi; do
  check "shell-$firmware" 0 "$pass" --iso "$out/shell.iso" --firmware $firmware
  check "noisy-$firmware" 0 "$pass" --iso "$out/noisy.iso" --firmware $firmware
  check "disk-$firmware" 0 "$pass" --disk "$out/shell.iso" --firmware $firmware
done
check login 0 "$pass" --iso "$out/login.iso" --firmware bios --login root --password-file "$out/password.txt"

check wrong-password 1 '^shell-prompt not reached.*refused the login' --iso "$out/login.iso" --firmware bios \
  --login root --password-file "$out/wrong-password.txt"
check banner 1 '^challenge-response not reached' --iso "$out/banner.iso" --firmware bios --total-timeout 75
check echo 1 '^challenge-response not reached' --iso "$out/echo.iso" --firmware bios --total-timeout 75
check stall 1 '^live-userspace not reached' --iso "$out/stall.iso" --firmware bios --total-timeout 60
check panic 1 '^live-userspace not reached.*Kernel panic' --iso "$out/panic.iso" --firmware bios --total-timeout 120
check truncated-bios 1 '^live-userspace not reached' --iso "$out/truncated.iso" --firmware bios --total-timeout 60
check truncated-uefi 1 '^live-userspace not reached.*grub rescue' --iso "$out/truncated.iso" --firmware uefi --total-timeout 60
check no-live-user 1 '^shell-prompt not reached' --iso "$out/shell.iso" --firmware bios --subject-kind image --total-timeout 60
check not-ferox 1 "ID is 'fixture', not 'ferox'" --iso "$out/imposter.iso" --firmware bios --subject-kind image
printf '{"kind": "ferox-image-build", "image": {"sha256": "%064d"}}\n' 0 > "$out/other-build.json"
check other-build 2 'other-build.json is about 0000' --iso "$out/shell.iso" --firmware bios --subject-kind image \
  --build-receipt "$out/other-build.json"
check missing 2 'No such file' --iso "$out/absent.iso" --firmware bios
check other-machine 2 'unapproved-machine' --iso "$out/shell.iso" --firmware bios --machine microvm
if [[ ! -w /dev/kvm ]]; then
  check no-kvm 2 '/dev/kvm' --iso "$out/shell.iso" --firmware bios --accel kvm
fi

# Power cuts and failing disks do what they say, in ten cuts at the same moment.
python3 "$here/power_and_fault_test.py" --iso "$out/shell.iso" --accel "$accel" --out "$out/power-and-faults" || bad=1

check rerun 0 "$pass" --iso "$out/shell.iso" --firmware bios
# How each capture ended, by its trace alone.
for expected in shell-bios:complete shell-uefi:complete noisy-bios:complete banner:incomplete stall:incomplete panic:failed truncated-uefi:failed; do
  seen=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["outcome"])' "$out/${expected%:*}/trace-index.json")
  [[ $seen == "${expected#*:}" ]] || { echo "WRONG   the trace of ${expected%:*} is $seen"; bad=1; }
done
# Who stopped each start, and that each machine left its record.
for expected in shell-bios:usable-shell noisy-uefi:usable-shell banner:unverified stall:unverified panic:guest-failed truncated-uefi:guest-failed \
  missing:not-started other-build:not-started other-machine:not-started; do
  seen=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["classification"]["outcome"])' "$out/${expected%:*}/diagnostic.json")
  [[ $seen == "${expected#*:}" ]] || { echo "WRONG   the start of ${expected%:*} is $seen"; bad=1; }
done
seen=$(python3 -c 'import json, sys; print(*(step["step"] for step in json.load(open(sys.argv[1]))["lifecycle"]))' "$out/shell-uefi/facts.json")
[[ $seen == "preflight launch interaction shutdown cleanup" ]] || { echo "WRONG   the life of shell-uefi is $seen"; bad=1; }
# One receipt of each kind, for the log.
for name in shell-bios shell-uefi banner panic other-build; do
  echo "EXAMPLE $name $(python3 -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$out/$name/receipt.json")"
done
# What was used is what is registered, and its receipts say that it is a fixture.
fixtures() { python3 "$here/../../scripts/check-boot-fixtures.py" --runner --made "$out"/*.lineage.json --receipts "$@"; }
mapfile -t honest < <(grep -l '"kind": "fixture"' "$out"/*/receipt.json)
fixtures "${honest[@]}" || { echo "WRONG   a fixture is not the registered one"; bad=1; }
# Two stand-ins above were offered as an image of Ferox. Then one gets another byte.
if said=$(fixtures "$out/not-ferox/receipt.json" 2>&1) || [[ $said != *fixture-as-ferox* ]]; then
  echo "WRONG   a stand-in passed for Ferox: $said"; bad=1
fi
printf 'x' >> "$out/echo.iso"
if said=$(fixtures "${honest[@]}" 2>&1) || [[ $said != *altered-fixture* ]]; then
  echo "WRONG   an altered stand-in was accepted: $said"; bad=1
fi
echo "FIXTURES $(python3 "$here/../../scripts/check-boot-fixtures.py" --runner)"
[[ $(sha256sum < "$out/shell.iso") == "$digest" ]] || { echo "WRONG   the good medium changed"; bad=1; }
exit $bad
