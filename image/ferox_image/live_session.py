"""The reviewed live session in image/live-session.json: who logs in, and what starts. Compares a root or a guest to it."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
import hashlib
import re
import shlex

from .documents import Diagnostic, Refusal, parse_json, pointer
from .lock import Fields
from .units import PROGRAM, RUNTIME, SYSTEM, USER, Units, suffix

ROLES = ("interactive", "administration", "service")
NOBODY = 65534
FIRST_USER = 1000
DESKTOP = frozenset({"graphical.target", "display-manager.service"})
NETWORK_WAIT = re.compile(r"network-online\.target|.*wait-online.*\.service")


@dataclass(frozen=True)
class Identity:
    name: str
    uid: int
    gid: int
    role: str
    home: str
    shell: str

    @property
    def can_log_in(self) -> bool:
        return Path(self.shell).name not in ("nologin", "false")


@dataclass(frozen=True)
class Startup:
    """What one service manager may start, each unit with its reason."""
    default_target: str
    generated: Mapping[str, tuple[str, ...]]
    targets: frozenset[str]
    starts: Mapping[str, str]
    on_demand: Mapping[str, str]
    session: Mapping[str, str]


@dataclass(frozen=True)
class Policy:
    identities: tuple[Identity, ...]
    home: Mapping[str, object]
    logins: tuple[str, ...]
    system: Startup
    user: Startup  # the manager of each user who logs in

    @property
    def live_user(self) -> Identity:
        return next(identity for identity in self.identities if identity.role == "interactive")


def decode(data: bytes) -> Policy:
    """Read the policy. Identities that share a name or a number are refused here, before any root exists."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind identities home logins startup userStartup")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    identities = tuple(_identity(found, value, ("identities", number))
                       for number, value in enumerate(top.items("identities")))
    found += collisions(identities)
    home = Fields(found, top.value.get("home"), ("home",), "path mode template files")
    logins = top.strings("logins")
    system, user = (_startup(found, top.value.get(key), key) for key in ("startup", "userStartup"))
    if found:
        raise Refusal(found)
    return Policy(identities, home.value, logins, system, user)


def _startup(found: list[Diagnostic], value: object, key: str) -> Startup:
    fields = Fields(found, value, (key,), "defaultTarget generated targets starts onDemand session")
    for part in ("starts", "onDemand", "session"):
        for unit, reason in _object(fields, part).items():
            if not isinstance(reason, str) or not reason.strip():
                found.append(Diagnostic("missing-reason", pointer(key, part, unit),
                                        "say why this unit may start", subject=unit))
    return Startup(fields.text("defaultTarget"),
                   {unit: tuple(wanted) for unit, wanted in _object(fields, "generated").items()},
                   frozenset(fields.strings("targets")), *(_object(fields, part) for part in ("starts", "onDemand", "session")))


def _object(fields: Fields, key: str) -> dict:
    value = fields.value.get(key, {})
    if not isinstance(value, dict):
        fields.wrong("wrong-type", key, "must be an object")
        return {}
    return value


def _identity(found: list[Diagnostic], value: object, path: tuple) -> Identity:
    fields = Fields(found, value, path, "name uid gid role home shell")
    numbers = {}
    for key in ("uid", "gid"):
        numbers[key] = fields.value.get(key)
        if type(numbers[key]) is not int:
            fields.wrong("wrong-type", key, "must be a number")
    return Identity(fields.text("name"), numbers["uid"], numbers["gid"], fields.text("role", choices=ROLES),
                    fields.text("home"), fields.text("shell"))


def collisions(identities: Iterable[Identity]) -> list[Diagnostic]:
    """One person logs in, services cannot, and nobody shares a name or a number."""
    found, identities = [], tuple(identities)
    for field in ("name", "uid", "gid"):
        owners: dict[object, list[str]] = {}
        for identity in identities:
            owners.setdefault(getattr(identity, field), []).append(identity.name)
        for value, names in owners.items():
            if len(names) > 1:
                found.append(Diagnostic("identity-collision", "/identities", f"{field} {value} belongs to one identity",
                                        subject=names[0], related=tuple(names[1:])))
    people = [identity.name for identity in identities if identity.role == "interactive"]
    if len(people) != 1:
        found.append(Diagnostic("interactive-count", "/identities", "there is exactly one interactive identity",
                                related=tuple(people)))
    for identity in identities:
        wrong = {"interactive": not identity.can_log_in or identity.uid in range(FIRST_USER) or identity.uid == NOBODY,
                 "administration": identity.uid != 0,
                 "service": identity.can_log_in or identity.uid not in (*range(1, FIRST_USER), NOBODY)}
        if wrong.get(identity.role):
            found.append(Diagnostic("role-mismatch", "/identities",
                                    f"number {identity.uid} and shell {identity.shell} do not fit the role {identity.role}",
                                    subject=identity.name))
    return found


def check_account_source(policy: Policy, sysusers: str) -> list[Diagnostic]:
    """The profile's sysusers file makes the live user. It has to say what the policy reserves."""
    live = policy.live_user
    lines = [line.split() for line in sysusers.splitlines() if line and not line.startswith("#")]
    if len(lines) == 1 and [*lines[0][:3], *lines[0][-2:]] == ["u", live.name, str(live.uid), live.home, live.shell]:
        return []
    return [Diagnostic("account-source", "/ferox-live.conf", "does not make exactly the live user of the policy",
                       subject=live.name)]


# --- A finished root ------------------------------------------------------------


def check_accounts(policy: Policy, root: Path) -> list[Diagnostic]:
    planned = {identity.name: identity for identity in policy.identities}
    present, found = {}, []
    for line in (root / "etc/passwd").read_text(encoding="utf-8").splitlines():
        name, secret, uid, gid, _, home, shell = line.split(":")
        if name in present:
            found.append(Diagnostic("repeated-account", "/etc/passwd", "an earlier line has the same name", subject=name))
        if secret != "x" and not secret.startswith(("!", "*")):  # an empty field opens the account, whatever shadow says
            found.append(Diagnostic("usable-password", "/etc/passwd", "no account may have a password or do without", subject=name))
        role = planned[name].role if name in planned else "service"
        present[name] = Identity(name, int(uid), int(gid), role, home, shell)
    for name in sorted(planned.keys() | present.keys()):
        if planned.get(name) != present.get(name):
            found.append(Diagnostic("account-mismatch", "/etc/passwd",
                                    f"the policy has {planned.get(name)}, the root has {present.get(name)}", subject=name))
    for line in (root / "etc/shadow").read_text(encoding="utf-8").splitlines():
        name, secret = line.split(":")[:2]
        if not secret.startswith(("!", "*")):
            found.append(Diagnostic("usable-password", "/etc/shadow", "no account may have a password", subject=name))
    return found


def home_inventory(home: Path) -> dict[str, dict]:
    """What a home holds: "." for the directory itself, and every path below it."""
    found = {}
    for path in (home, *sorted(home.rglob("*"))):
        status = path.lstat()
        entry = {"mode": f"{status.st_mode & 0o7777:o}", "uid": status.st_uid, "gid": status.st_gid}
        if path.is_symlink():
            entry["link"] = str(path.readlink())
        elif path.is_file():
            entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        found[path.relative_to(home).as_posix()] = entry
    return found


def check_home(policy: Policy, inventory: Mapping[str, dict]) -> list[Diagnostic]:
    """The live user's home holds the reviewed files and nothing else, and all of it is theirs."""
    live, found = policy.live_user, []
    planned = {".": {"mode": policy.home["mode"]}, **policy.home["files"]}
    for name, entry in inventory.items():
        owner = (entry["uid"], entry["gid"])
        content = {key: value for key, value in entry.items() if key not in ("uid", "gid")}
        if name not in planned:
            found.append(Diagnostic("unapproved-home-file", live.home, "is not in the reviewed home", subject=name))
        elif content != planned[name]:
            found.append(Diagnostic("changed-home-file", live.home, f"is {content}, not {planned[name]}", subject=name))
        if owner != (live.uid, live.gid):
            found.append(Diagnostic("wrong-owner", live.home, f"belongs to {owner[0]}:{owner[1]}", subject=name))
    return found + [Diagnostic("missing-home-file", live.home, "is not there", subject=name)
                    for name in planned.keys() - inventory.keys()]


def units_of(policy: Policy, root: Path) -> Units:
    return Units(root, policy.system.generated)


def user_units_of(policy: Policy, root: Path) -> Units:
    return Units(root, policy.user.generated, USER)


def check_default_target(startup: Startup, units: Units) -> list[Diagnostic]:
    target = units.canonical("default.target")
    if target == startup.default_target:
        return []
    return [Diagnostic("default-target", f"{place(units)}/default.target", f"leads to {target}", subject=target)]


def place(units: Units) -> str:
    """Where a finding is: nothing for the system's manager, "/user" for the live user's."""
    return "" if units.manager is SYSTEM else f"/{units.manager.name}"


def check_logins(policy: Policy, units: Units) -> list[Diagnostic]:
    """Each local login must be reached from the default target with local means only."""
    started, target = units.started("default.target"), units.canonical("default.target")
    found = check_default_target(policy.system, units)
    missing = {name: edge for name, edge in started.items() if units.unit(name).state == "missing"}
    for login in policy.logins:
        if login not in started:
            found.append(Diagnostic("login-not-started", f"/{target}", "the default target does not start this login",
                                    subject=login))
            continue
        user = login_user(units, login)
        if user != policy.live_user.name:
            found.append(Diagnostic("login-identity", f"/{login}", f"logs in {user or 'nobody'}, not the live user",
                                    subject=login))
        source = started[login].source
        while source:
            if source in DESKTOP:
                found.append(Diagnostic("desktop-required", f"/{source}", "only a desktop starts this login",
                                        subject=login, related=(source,)))
            source = started[source].source
        for name, edge in units.needed(login).items():
            if name in DESKTOP:
                found.append(Diagnostic("desktop-required", f"/{edge.source}", "a login depends on a desktop",
                                        subject=login, related=(name,)))
            if units.unit(name).state in ("missing", "masked"):
                found.append(Diagnostic("missing-requirement", f"/{edge.source}",
                                        "a login needs a unit that is not in the image", subject=name,
                                        related=affected(units, name, started)))
        for name, chain in units.waits_for(login, started).items():
            if NETWORK_WAIT.fullmatch(name):
                found.append(Diagnostic("login-waits-for-network", f"/{chain[-2]}", "a login waits for a connection",
                                        subject=login, related=tuple(chain[1:])))
    for name, edge in missing.items():
        if edge.kind == "requires" and not any(name in units.needed(login) for login in policy.logins):
            found.append(Diagnostic("missing-requirement", f"/{edge.source}", "a started unit needs one that is absent",
                                    subject=name, related=affected(units, name, started)))
    try:
        units.order(started)
    except Refusal as refusal:
        found += refusal.diagnostics
    return found


def login_user(units: Units, login: str) -> str:
    """The account that agetty logs in without a question. The last option counts, as in agetty itself."""
    command, user = shlex.split(units.unit(login).last("Service", "ExecStart")), ""
    for number, word in enumerate(command):
        if word in ("-a", "--autologin"):
            user = "".join(command[number + 1:number + 2])
        elif word.startswith("--autologin="):
            user = word.split("=", 1)[1]
    return user


def affected(units: Units, name: str, started: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(other for other in started if other != name and name in units.needed(other)))


def absent_options(units: Units) -> list[str]:
    """Units that are only wished for and are not there. The start goes on without them."""
    return sorted(name for name, edge in units.started("default.target").items()
                  if edge.kind == "wants" and units.unit(name).state == "missing")


def check_starts(startup: Startup, units: Units) -> list[Diagnostic]:
    """Every start, direct or by a trigger, must have a reviewed reason, and none may listen to the network."""
    started, top = units.started("default.target"), place(units)
    indirect = units.indirect(started)
    found = [] if units.manager is SYSTEM else check_default_target(startup, units)  # check_logins does the system's
    approved = startup.targets | startup.starts.keys()
    for name, edge in started.items():
        if suffix(name) not in RUNTIME and name not in approved and units.unit(name).state != "missing":
            found.append(Diagnostic("unapproved-start", f"{top}/{edge.source}", "starts without a reviewed reason",
                                    subject=name))
    for name in (*started, *(name for name in indirect if name not in started)):
        for address in remote_addresses(units, name):
            found.append(Diagnostic("remote-listener", f"{top}/{name}", f"listens to the network at {address}",
                                    subject=name))
    for name, sources in indirect.items():
        if name not in approved and name not in startup.on_demand:
            found.append(Diagnostic("unapproved-trigger", f"{top}/{sources[0]}", "can be started without a reviewed reason",
                                    subject=name, related=tuple(sources)))
    for names, present, does in ((approved, started, "start"), (startup.on_demand.keys(), indirect, "start on demand")):
        found += [Diagnostic("reviewed-but-absent", f"{top}/startup", f"is in the policy, but does not {does}", subject=name)
                  for name in sorted(names - present.keys())]
    return found


def remote_addresses(units: Units, name: str) -> list[str]:
    if name.startswith(PROGRAM) or suffix(name) != ".socket":
        return []
    unit = units.unit(name)
    return [address for key in ("ListenStream", "ListenDatagram", "ListenSequentialPacket")
            for address in unit.values("Socket", key) if not address.startswith(("/", "@", "%"))]


def check(policy: Policy, root: Path) -> list[Diagnostic]:
    units, home = units_of(policy, root), root / policy.live_user.home.lstrip("/")
    return [*check_accounts(policy, root), *check_home(policy, home_inventory(home) if home.is_dir() else {}),
            *check_logins(policy, units), *check_starts(policy.system, units),
            *check_starts(policy.user, user_units_of(policy, root))]


def service_states(startup: Startup, units: Units) -> dict[str, dict]:
    """The table behind the review: what starts by itself, what can start later, and what is only installed."""
    started = units.started("default.target")
    indirect = units.indirect(started)
    rows = {}
    for name, edge in started.items():
        if suffix(name) in RUNTIME:
            continue
        unit = units.unit(name)
        reason = startup.starts.get(name) or ("a point in the start" if name in startup.targets else "")
        rows[name] = {"state": "enabled", "by": f"{edge.source} {edge.kind}".strip(), "reason": reason,
                      "needs": sorted(unit.required), "triggers": units.triggered(unit) or ""}
    for name, sources in indirect.items():
        rows.setdefault(name, {"state": "on demand", "by": ", ".join(sources), "reason": startup.on_demand.get(name, "")})
    for name in units.installed():
        name = units.canonical(name)
        rows.setdefault(name, {"state": "masked" if units.unit(name).state == "masked" else "installed"})
    return dict(sorted(rows.items()))


# --- A running guest --------------------------------------------------------------


def unexpected(startup: Startup, observed: Iterable[str]) -> list[str]:
    """Units that a guest started and that the policy does not explain."""
    known = startup.targets | startup.starts.keys() | startup.on_demand.keys()
    templates = [name.replace("@.", "@*.") for name in startup.on_demand if "@." in name]
    return sorted(name for name in set(observed) if name not in known
                  and not any(fnmatchcase(name, pattern) for pattern in (*templates, *startup.session)))
