import sys, subprocess, json, base64, re, io, tarfile, os
from pathlib import Path
sys.path.insert(0, "tests/boot")
if sys.argv[1] == "root":
    root = Path(sys.argv[2])
    owned = set()
    for f in (root/"var/lib/pacman/local").glob("*/files"):
        sec = None
        for line in f.read_text().splitlines():
            if line.startswith("%"): sec = line
            elif line and sec == "%FILES%": owned.add(line.rstrip("/"))
    un = []
    for d, ds, fs in os.walk(root):
        for n in ds + fs:
            p = Path(d, n); r = str(p.relative_to(root))
            if r not in owned:
                st = p.lstat(); un.append(f"{oct(st.st_mode)[2:]} {st.st_uid}:{st.st_gid} {st.st_size} {r}" + (f" -> {os.readlink(p)}" if p.is_symlink() else ""))
    un = [u for u in un if "var/lib/pacman/local/" not in u]
    print("UNOWNED", len(un)); print("\n".join(sorted(un, key=lambda u: u.split()[3])[:900]))
    names = ["etc/systemd", "usr/lib/systemd", "etc/passwd", "etc/group", "etc/shadow", "etc/gshadow", "etc/skel", "etc/profile", "etc/profile.d", "etc/bash.bashrc", "etc/pam.d", "etc/sudoers", "etc/sudoers.d", "etc/nsswitch.conf", "etc/shells", "usr/lib/sysusers.d", "usr/lib/tmpfiles.d", "etc/tmpfiles.d", "usr/share/dbus-1/system-services", "usr/share/dbus-1/services", "etc/dbus-1", "usr/share/dbus-1/system.d", "etc/xdg", "home", "root", "etc/environment", "etc/login.defs", "etc/locale.conf", "etc/fstab", "etc/machine-id", "etc/ld.so.conf", "etc/inputrc", "usr/lib/udev/rules.d", "etc/udev", "etc/pacman.conf","etc/NetworkManager", "usr/lib/NetworkManager/conf.d", "etc/crypttab", "etc/ssl/openssl.cnf"]
    buf = io.BytesIO()
    def flt(ti):
        n = ti.name
        if ti.isfile() and (ti.size > 300000 or not re.search(r"^(etc|home|root|usr/lib/(sysusers|tmpfiles|udev|NetworkManager)|usr/share/dbus)|\.(service|socket|timer|target|path|mount|automount|slice|swap|conf|preset|wants|requires|network|link)$", n)): return None
        return ti
    with tarfile.open(fileobj=buf, mode="w:xz") as t:
        for n in names:
            if (root/n).exists(): t.add(root/n, n, filter=flt)
    data = base64.b64encode(buf.getvalue()).decode()
    print("TARSIZE", len(data))
    for i in range(0, len(data), 4000): print("TAR:" + data[i:i+4000])
    print("GENERATORS", sorted(os.listdir(root/"usr/lib/systemd/system-generators")))
    sys.exit()
from serial_vm import SerialVM, LIVE_PROMPT, SerialTimeout
iso, out = sys.argv[2:4]
def guest(name, cmds, **kw):
    print(f"##### {name}", flush=True)
    try:
        with SerialVM(iso=iso, firmware=kw.pop("firmware", "bios"), accel="kvm", out_dir=f"{out}/{name}", **kw) as vm:
            c = vm.challenge(LIVE_PROMPT, 240); print("prompt", c.prompt_at, c.answered_at)
            vm.run("sudo -n dmesg -n 1", LIVE_PROMPT)
            for cmd in cmds:
                try: st, o = vm.run(cmd, LIVE_PROMPT, 180)
                except SerialTimeout as e:
                    print("TIMEOUT", cmd, str(e)[-600:]); vm.send("\x03\r"); continue
                print(f"$ {cmd}  [{st}]\n{o}", flush=True)
    except Exception as e:
        print("ERROR", type(e).__name__, str(e)[-1500:], flush=True)
S = "export SYSTEMD_COLORS=0 SYSTEMD_PAGER= "
STATE = ["timeout 150 systemctl is-system-running --wait", "systemctl list-units --failed --plain --no-legend"]
guest("plain", [S, *STATE, "id; tty; echo $HOME; ls -la ~; pwd; echo $PATH; env | sort",
  "sudo passwd -S root; sudo passwd -S live; passwd -S root; sudo -l",
  "ss -ltunp; sudo ss -lxnp",
  "systemctl list-units --all --plain --no-legend --full --type=service,socket,timer,path,target,mount,automount,swap | awk '{print $1,$2,$3,$4}'",
  "systemctl list-sockets --all --no-legend; systemctl list-timers --all --no-legend; systemctl list-paths --all --no-legend",
  "sudo journalctl -b -o json --output-fields=UNIT,JOB_TYPE,JOB_RESULT _PID=1 JOB_TYPE=start | grep -o '\"UNIT\":\"[^\"]*\"' | sort | uniq -c",
  "sudo journalctl -b -o short-monotonic _PID=1 | cat | cut -c1-140 | head -150",
  "systemctl list-dependencies --plain --no-pager default.target", "systemd-analyze critical-chain --no-pager getty.target",
  "journalctl --disk-usage; sudo journalctl --header | grep -i 'usage\\|path'; sudo journalctl -b | grep -i 'journal' | head; ls -la /var/log /run/log/journal",
  "findmnt -rno TARGET,SOURCE,FSTYPE,OPTIONS | cut -c1-200", "cat /proc/cmdline; cat /sys/class/tty/console/active; ls /run/systemd/generator* -R; tty; stty -a",
  "loginctl; loginctl show-session self | head -30; loginctl show-seat seat0 | head",
  "sudo touch /etc/x\x03", "ls /etc/x", "ls /proc/*/exe -l 2>/dev/null | grep -c sshd; pacman -Q | wc -l; pacman -Sw --noconfirm less; sudo pacman -Sw --noconfirm less; ls /var/cache/pacman/pkg /var/lib/pacman/sync",
  "sudo find / -xdev -newer /proc/1/cmdline -type f 2>/dev/null | grep -v '^/proc\\|^/sys' | head -80", "date; timedatectl; locale; LANG=xx_XX.UTF-8 locale; LANG=xx_XX.UTF-8 bash -c 'echo ok é'; TERM=nosuch less --version | head -1; TERM=nosuch nano --version | head -1; man ls | head -3",
  "ls -la /etc/.updated /var/.updated; systemctl show systemd-sysusers.service systemd-tmpfiles-setup.service -p Id,ConditionResult,ActiveState,ExecMainStartTimestamp",
  "cut -d: -f1,3,4,6,7 /etc/passwd; sudo cut -d: -f1,2 /etc/shadow; systemd-creds list --system; ls /run/credentials/@system",
])
marker = "[Unit]\nDescription=Marker\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/bin/true\n"
guest("marker", [S, *STATE, "systemctl status --no-pager ferox-marker.service", "ls /run/systemd/generator* -R | head -60", "sudo ls -la /run/credentials/@system; lsmod | grep -i dmi; systemd-detect-virt"], credentials={
  "systemd.extra-unit.ferox-marker.service": marker,
  "systemd.unit-dropin.multi-user.target": "[Unit]\nWants=ferox-marker.service\n"})
guest("nm-broken", [S, *STATE, "systemctl status --no-pager NetworkManager.service"], credentials={
  "systemd.unit-dropin.NetworkManager.service": "[Service]\nExecStart=\nExecStart=/usr/bin/false\nRestart=no\n"})
guest("logind-broken", [S, *STATE, "id; sudo id", "systemctl list-units --all --plain --no-legend systemd-logind.service dbus-broker.service"], credentials={
  "systemd.unit-dropin.systemd-logind.service": "[Service]\nExecStart=\nExecStart=/usr/bin/false\nRestart=no\n"})
