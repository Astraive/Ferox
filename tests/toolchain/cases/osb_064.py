"""OSB-064: a root is assembled from the local inputs alone."""
import re
import shutil
import subprocess

import evidence
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-064", "Offline assembly trace",
    limits=("One small package, installed by the pinned pacman as the image build does it, in a chroot whose only network "
            "device is down. The image workflow assembles the whole image twice without a network, and once without zlib.",))
LOCK, PROFILE = "image/inputs.lock.json", "image/profile/pacman.conf"
CACHE = "/var/cache/pacman/pkg"
# Where a read may come from: the inputs, the pinned root's own files, and the new root.
LOCAL = ("/var/cache/pacman/pkg/", "/srv/ferox/index/", "/etc/", "/usr/", "/lib", "/bin/", "/var/lib/pacman/", "/dev/", "/proc/", "/sys/", "/run/", "/tmp/")


def assemble(work, name: str, drop: bool) -> dict:
    """Install a package without its dependencies into an empty root, under strace."""
    package = next(item for item in decode((work / "inputs.lock.json").read_bytes()).packages
                   if (item.target, item.name) == ("image", name))
    cache, root = work / "cache", work / "root"
    cache.mkdir()
    (root / "var/lib/pacman/sync").mkdir(parents=True)
    shutil.copytree("/srv/ferox/index", root / "var/lib/pacman/sync", dirs_exist_ok=True)
    if not drop:
        for ending in ("", ".sig"):
            shutil.copyfile(f"{CACHE}/{package.filename}{ending}", cache / f"{package.filename}{ending}")
    config = work / "build-pacman.conf"
    config.write_text(re.sub(r"(?m)^Server = .*", "Server = file:///srv/ferox/index", (work / "pacman.conf").read_text()))
    trace = work / "trace"
    run = subprocess.run(["strace", "--follow-forks", "--trace=openat,open,socket,connect", "--output", trace, "pacman", "--config",
                          config, "--root", root, "--cachedir", cache, "--sync", "--noconfirm", "--nodeps", "--nodeps", "--noscriptlet",
                          name], capture_output=True, text=True, env={"PATH": "/usr/bin", "LC_ALL": "C", "HOME": "/root"})
    text = trace.read_text()
    reads = re.findall(r'open(?:at)?\((?:[^,"]+, )?"(/[^"]*)".*\) = \d', text)
    here = f"{work}/"
    result = {
        "installed": (root / "var/lib/pacman/local" / f"{name}-{package.version}/desc").is_file(),
        "status": "done" if run.returncode == 0 else "stopped",
        "readElsewhere": sorted({path for path in reads if not f"{path}/".startswith((*LOCAL, here)) and path != "/"}),
        "packageReadFromCache": any(path == str(cache / package.filename) for path in reads),
        "networkConnections": len(re.findall(r"connect\(\d+, \{sa_family=AF_INET6?,", text)),
        "networkSockets": len(re.findall(r"socket\(AF_INET6?,", text)),  # curl opens one to ask whether IPv6 exists
        "missing": sorted({line.split("'")[1].partition("-")[0] for line in run.stderr.splitlines()
                           if line.startswith("error: failed retrieving file")}),
        "devices": sorted(line.split(":")[0].strip() for line in open("/proc/net/dev", encoding="ascii").readlines()[2:]),
        "routes": len(open("/proc/net/route", encoding="ascii").readlines()[1:])}
    for path in (cache, root):
        shutil.rmtree(path)
    for path in (config, trace):
        path.unlink()
    return result


@ticket.reference("Install one locked package into an empty root, with its file in the cache and no route to a network.",
                  expected="Every read is accounted for locally.",
                  require={"status": "done", "installed": True, "readElsewhere": [], "packageReadFromCache": True, "networkConnections": 0,
                           "devices": ["lo"], "routes": 0}, inputs=(LOCK, PROFILE))
def preloaded(work):
    return assemble(work, "zlib", drop=False)


@ticket.contrasting("Take the package file out of the cache.",
                    expected="Return a local miss without switching to online resolution.",
                    require={"status": "stopped", "installed": False, "missing": ["zlib"], "networkConnections": 0, "readElsewhere": []},
                    inputs=(LOCK, PROFILE))
def dropped(work):
    return assemble(work, "zlib", drop=True)
