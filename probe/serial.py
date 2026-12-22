"""Start many guests and show the bytes around every character of the serial line that does not decode."""
import sys
from pathlib import Path
sys.path.insert(0, "tests/boot")
from serial_vm import SerialVM, LIVE_PROMPT, SerialTimeout
iso, out = sys.argv[1:3]
for n in range(24):
    fw = "uefi" if n % 4 else "bios"
    d = Path(out) / f"s{n}"
    with SerialVM(iso=iso, firmware=fw, accel="kvm", out_dir=d) as vm:
        try:
            c = vm.challenge(LIVE_PROMPT, 240)
            vm.run("timeout 100 systemctl is-system-running --wait", LIVE_PROMPT, 120)
            at = c.prompt_at
        except SerialTimeout as e:
            at = f"timeout {str(e)[-300:]}"
    raw = (d / "serial.raw").read_bytes()
    bad, pos = [], 0
    while pos < len(raw):
        try:
            raw[pos:].decode(); break
        except UnicodeDecodeError as e:
            bad.append(pos + e.start); pos += e.end
    print("GUEST", n, fw, len(raw), "prompt", at, "bad", len(bad), "nonascii", sum(b > 127 for b in raw), flush=True)
    for b in bad[:5]: print("   AT", b, raw[max(0, b - 220):b + 120], flush=True)
