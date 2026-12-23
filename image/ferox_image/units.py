"""What systemd would start from a root directory, worked out from its unit files alone."""
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
import configparser
import re

from .documents import refuse

UDEV_RULES = ("etc/udev/rules.d", "usr/lib/udev/rules.d")
MAX_LINKS = 8
REQUIRED = ("Requires", "Requisite", "BindsTo")
WANTED = ("Wants", "Upholds")
# A unit of these types starts another one later, without that one being enabled.
TRIGGERS = (".socket", ".timer", ".path", ".automount")
# systemd makes these itself, so they need no file.
RUNTIME = (".slice", ".device", ".scope")
# In place of a unit's name: a program that the message bus starts itself.
PROGRAM = "program:"
UNIT_FILE = re.compile(r".+\.(?:service|socket|timer|path|target|mount|automount|swap|slice)")


@dataclass(frozen=True)
class Manager:
    """One of systemd's service managers: where its units and bus services are, and what its units start after."""
    name: str
    directories: tuple[str, ...]  # the first one that has a unit wins
    bus_services: tuple[str, ...]
    udev_key: str
    early: str  # the target that a unit with default dependencies requires


SYSTEM = Manager("system", ("etc/systemd/system", "usr/local/lib/systemd/system", "usr/lib/systemd/system"),
                 ("usr/local/share/dbus-1/system-services", "usr/share/dbus-1/system-services"),
                 "SYSTEMD_WANTS", "sysinit.target")
# The manager of each user who logged in. Units in a home are not read: the reviewed home has none.
USER = Manager("user", ("etc/xdg/systemd/user", "etc/systemd/user", "usr/local/share/systemd/user",
                        "usr/share/systemd/user", "usr/local/lib/systemd/user", "usr/lib/systemd/user"),
               ("usr/local/share/dbus-1/services", "usr/share/dbus-1/services"), "SYSTEMD_USER_WANTS", "basic.target")


@dataclass
class Unit:
    name: str
    state: str  # "loaded", "masked", "missing", or "runtime" for one that systemd makes itself
    settings: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    required: set[str] = field(default_factory=set)
    wanted: set[str] = field(default_factory=set)
    after: set[str] = field(default_factory=set)
    before: set[str] = field(default_factory=set)

    @property
    def default_dependencies(self) -> bool:
        return self.last("Unit", "DefaultDependencies", "yes").lower() not in ("no", "false", "off", "0")

    def values(self, section: str, key: str) -> list[str]:
        return self.settings.get((section, key), [])

    def last(self, section: str, key: str, default: str = "") -> str:
        return next(iter(self.values(section, key)[-1:]), default)

    def words(self, section: str, key: str) -> list[str]:
        return " ".join(self.values(section, key)).split()


@dataclass(frozen=True)
class Edge:
    """Why a unit is started: which unit asks for it, and whether that one fails without it."""
    unit: str
    kind: str  # "requires" or "wants"
    source: str


def suffix(name: str) -> str:
    return name[name.rindex("."):]


def template(name: str) -> tuple[str, str]:
    """Split "getty@tty1.service" into the template's name and the instance; the latter is empty for other units."""
    match = re.fullmatch(r"([^@]+@)(.+)(\.[a-z]+)", name)
    return (match[1] + match[3], match[2]) if match else (name, "")


class Units:
    """One manager's units in a root. `generated` names what generators add at boot: unit -> units it wants."""

    def __init__(self, root: Path, generated: Mapping[str, Iterable[str]] | None = None, manager: Manager = SYSTEM):
        self.root = root
        self.manager = manager
        self.generated = {name: set(wanted) for name, wanted in (generated or {}).items()}
        self._units: dict[str, Unit] = {}
        self._aliases: dict[str, set[str]] = {}
        for name in self.installed():
            if (real := self.canonical(name)) != name:
                self._aliases.setdefault(real, set()).add(name)

    # --- Files ----------------------------------------------------------------

    def _find(self, name: str) -> tuple[Path, str] | None:
        """The file or link that defines a unit, and the name that it was found under."""
        for candidate in dict.fromkeys((name, template(name)[0])):
            for directory in self.manager.directories:
                path = self.root / directory / candidate
                if path.is_symlink() or path.is_file():
                    return path, candidate
        return None

    def _resolve(self, name: str) -> tuple[str, str, Path | None]:
        """Follow links by name, as systemd does: a link to another unit's file makes an alias of that unit."""
        for _ in range(MAX_LINKS):
            found = self._find(name)
            if found is None:
                return name, "runtime" if suffix(name) in RUNTIME else "missing", None
            path, candidate = found
            if not path.is_symlink():
                return name, "loaded" if path.stat().st_size else "masked", path
            target = path.readlink()
            if str(target) == "/dev/null":
                return name, "masked", None
            instance = template(name)[1]
            aliased = target.name.replace("@.", f"@{instance}.") if instance else target.name
            if aliased == name:  # the same name in another directory
                real = self.root / str(target).lstrip("/") if target.is_absolute() else path.parent / target
                return name, "loaded" if real.is_file() else "missing", real if real.is_file() else None
            name = aliased
        raise refuse("link-loop", "/", "the links of a unit lead nowhere", subject=name)

    def canonical(self, name: str) -> str:
        return self._resolve(name)[0]

    def _names(self, name: str) -> list[str]:
        """The names whose .d, .wants and .requires directories count for a unit, the most general first."""
        base, _ = template(name)
        kind = suffix(name)
        stem = base.removesuffix(kind)
        parts = stem.split("-")
        prefixes = ["-".join(parts[:count]) + "-" + kind for count in range(1, len(parts))]
        return list(dict.fromkeys((*prefixes, base, name)))

    def _drop_ins(self, name: str) -> list[Path]:
        found: dict[str, Path] = {}
        # In reverse, so that a file in /etc replaces one of the same name in /usr/lib.
        for directory in reversed(self.manager.directories):
            for owner in (suffix(name)[1:], *self._names(name)):
                for path in (self.root / directory / f"{owner}.d").glob("*.conf"):
                    found[path.name] = path
        return [found[key] for key in sorted(found)]

    def _linked(self, name: str, kind: str) -> set[str]:
        return {path.name for directory in self.manager.directories for owner in self._names(name)
                for path in (self.root / directory / f"{owner}.{kind}").glob("*")}

    # --- Units ----------------------------------------------------------------

    def unit(self, name: str) -> Unit:
        name = self.canonical(name)
        if name not in self._units:
            self._units[name] = self._load(name)
        return self._units[name]

    def _load(self, name: str) -> Unit:
        name, state, path = self._resolve(name)
        unit = Unit(name, state)
        if path is None or state != "loaded":
            return unit
        for source in (path, *self._drop_ins(name)):
            self._parse(source, unit)
        for key in REQUIRED:
            unit.required |= self._units_in(unit, key)
        for key in WANTED:
            unit.wanted |= self._units_in(unit, key)
        for alias in (name, *self._aliases.get(name, ())):
            unit.required |= {self.canonical(other) for other in self._linked(alias, "requires")}
            unit.wanted |= {self.canonical(other) for other in self._linked(alias, "wants")}
        unit.wanted |= self.generated.get(name, set())
        unit.after, unit.before = self._units_in(unit, "After"), self._units_in(unit, "Before")
        self._implicit(unit)
        return unit

    def _units_in(self, unit: Unit, key: str) -> set[str]:
        return {self.canonical(name) for name in unit.words("Unit", key)}

    def _parse(self, path: Path, unit: Unit) -> None:
        section, pending = "", ""
        values = {"%i": template(unit.name)[1], "%I": template(unit.name)[1].replace("-", "/"), "%n": unit.name,
                  "%N": unit.name.removesuffix(suffix(unit.name)), "%%": "%",
                  "%p": template(unit.name)[0].removesuffix(suffix(unit.name)).rstrip("@")}
        for line in path.read_text(encoding="utf-8").splitlines():
            if pending and re.match(r"\s*[#;]", line):
                continue  # a comment inside a continued value
            line, pending = pending + line.strip(), ""
            if line.endswith("\\"):
                pending = line[:-1] + " "
            elif line.startswith("["):
                section = line.strip("[]")
            elif line and line[0] not in "#;" and "=" in line:
                key, value = (part.strip() for part in line.split("=", 1))
                value = re.sub("%.", lambda match: values.get(match[0], match[0]), value)
                if value:
                    unit.settings.setdefault((section, key), []).append(value)
                elif (section, key) not in {("Unit", name) for name in (*REQUIRED, *WANTED, "After", "Before")}:
                    unit.settings.pop((section, key), None)  # an empty value forgets the earlier ones

    def _implicit(self, unit: Unit) -> None:
        """The dependencies that systemd adds by itself, as in systemd.service(5) and its siblings."""
        kind, triggered = suffix(unit.name), self.triggered(unit)
        if triggered:
            unit.before.add(triggered)
        if kind == ".service":
            sockets = {self.canonical(name) for name in unit.words("Service", "Sockets")}
            unit.wanted |= sockets
            unit.after |= sockets
            if unit.last("Service", "Type") == "dbus" or unit.values("Service", "BusName"):
                unit.required.add("dbus.socket")
                unit.after.add("dbus.socket")
        if not unit.default_dependencies:
            return
        if kind in (".service", ".socket", ".timer", ".path"):
            if kind == ".service" or self.manager is SYSTEM:
                unit.required.add(self.manager.early)
                unit.after |= {self.manager.early} | ({"basic.target"} if kind == ".service" else set())
        if kind == ".timer" and any(key.startswith("OnCalendar") for _, key in unit.settings):
            unit.after |= {"time-set.target", "time-sync.target"}
        if kind in (".mount", ".automount") and unit.name != "-.mount":
            unit.before.add("local-fs.target")
            unit.after.add("local-fs-pre.target")
        if kind in (".socket", ".timer", ".path"):
            unit.before.add({".socket": "sockets.target", ".timer": "timers.target", ".path": "paths.target"}[kind])

    def triggered(self, unit: Unit) -> str | None:
        """The unit that a socket, timer, path or automount starts when it fires."""
        kind = suffix(unit.name)
        if kind not in TRIGGERS or unit.state != "loaded":
            return None
        stem = unit.name.removesuffix(kind)
        section, key, other = {".socket": ("Socket", "Service", ".service"), ".timer": ("Timer", "Unit", ".service"),
                               ".path": ("Path", "Unit", ".service"), ".automount": ("Automount", "", ".mount")}[kind]
        if kind == ".socket" and unit.last("Socket", "Accept").lower() in ("yes", "true", "on", "1"):
            return f"{stem}@.service"
        return self.canonical(unit.last(section, key, stem + other))

    # --- The graph --------------------------------------------------------------

    def started(self, target: str) -> dict[str, Edge]:
        """Everything that starting a unit pulls in, each with the first request for it. Absent units are included."""
        first = self.canonical(target)
        found = {first: Edge(first, "requires", "")}
        queue = [first]
        for name in queue:
            unit = self.unit(name)
            for kind, names in (("requires", unit.required), ("wants", unit.wanted)):
                for other in sorted(map(self.canonical, names)):
                    if other not in found:
                        found[other] = Edge(other, kind, name)
                        queue.append(other)
        return {name: edge for name, edge in found.items() if self.unit(name).state != "masked" or name == first}

    def needed(self, name: str) -> dict[str, Edge]:
        """Everything without which a unit cannot start."""
        first = self.canonical(name)
        found = {first: Edge(first, "requires", "")}
        queue = [first]
        for name in queue:
            for other in sorted(map(self.canonical, self.unit(name).required)):
                if other not in found:
                    found[other] = Edge(other, "requires", name)
                    queue.append(other)
        return found

    def predecessors(self, names: Iterable[str]) -> dict[str, set[str]]:
        """For each unit, the ones among `names` that have to be done first."""
        names = {name for name in names if self.unit(name).state == "loaded"}
        first = {name: self.unit(name).after & names for name in names}
        for name in names:
            unit = self.unit(name)
            for other in unit.before & names:
                first[other].add(name)
        for name in names:
            unit = self.unit(name)
            if suffix(name) == ".target" and unit.default_dependencies:
                first[name] |= {other for other in (unit.required | unit.wanted) & names
                                if self.unit(other).default_dependencies and name not in first[other]}
            first[name].discard(name)
        return first

    def order(self, names: Iterable[str]) -> list[str]:
        """One order that respects every dependency, always the same. A loop is refused, with its units in turn."""
        first = self.predecessors(names)
        done: list[str] = []
        left = dict(first)
        while left:
            ready = sorted(name for name, others in left.items() if not others & left.keys())
            if not ready:
                raise refuse("ordering-loop", "/", "these units wait for each other", related=tuple(self._loop(left)))
            done += ready
            for name in ready:
                del left[name]
        return done

    @staticmethod
    def _loop(left: Mapping[str, set[str]]) -> list[str]:
        """Every unit here waits for another, so walking backwards has to come round."""
        path = [min(left)]
        while path.count(path[-1]) < 2:
            path.append(min(left[path[-1]] & left.keys()))
        loop = path[path.index(path[-1]):]
        return loop[::-1]

    def waits_for(self, name: str, names: Iterable[str]) -> dict[str, list[str]]:
        """What a unit waits for among `names`, directly or not, each with the chain that leads there."""
        first = self.predecessors(names)
        chains = {self.canonical(name): [self.canonical(name)]}
        queue = list(chains)
        for current in queue:
            for other in sorted(first.get(current, ())):
                if other not in chains:
                    chains[other] = [*chains[current], other]
                    queue.append(other)
        return chains

    # --- Starts that no enabled unit asks for -------------------------------------

    def later(self, unit: Unit) -> set[str]:
        """The units that another one starts by itself after its own start: when it fires, ends or fails."""
        names = {name for key in ("OnFailure", "OnSuccess") for name in self._units_in(unit, key)}
        return names | {name for name in (self.triggered(unit),) if name}

    def indirect(self, started: Mapping[str, Edge]) -> dict[str, list[str]]:
        """Units that can start later by themselves, each with what starts it: units, bus names and udev rules."""
        found: dict[str, set[str]] = {}
        programs: dict[str, set[str]] = {}
        queue = list(started)

        def add(name: str, source: str) -> None:
            if self.unit(name).state == "masked":
                return
            if name not in found and name not in started:
                queue.append(name)
            found.setdefault(name, set()).add(source)

        for directory in self.manager.bus_services:
            for path in sorted((self.root / directory).glob("*.service")):
                entry = configparser.ConfigParser(interpolation=None, strict=False)
                entry.read_string(path.read_text(encoding="utf-8"))
                service = entry["D-BUS Service"]
                program, name = service["Exec"].split()[0], service.get("SystemdService")
                if name and self.unit(name).state == "loaded":
                    add(self.canonical(name), f"bus:{service['Name']}")
                elif not name and Path(program).name != "false":  # the bus itself starts this program
                    programs.setdefault(PROGRAM + program, set()).add(f"bus:{service['Name']}")
        for name, source in self._udev_requests():
            add(name, source)
        for name in queue:
            for other in sorted(self.later(self.unit(name))):
                add(other, name)
            if name not in started:  # it brings its own requests along
                for other in sorted(self.started(name).keys() - started.keys() - found.keys()):
                    if suffix(other) not in RUNTIME:
                        add(other, name)
        return {name: sorted(sources) for name, sources in sorted((found | programs).items())}

    def _udev_requests(self) -> Iterator[tuple[str, str]]:
        for directory in UDEV_RULES:
            for path in sorted((self.root / directory).glob("*.rules")):
                text = path.read_text(encoding="utf-8")
                requests = re.findall(rf'ENV\{{{self.manager.udev_key}\}}\s*\+?=\s*"([^"]+)"', text)
                if self.manager is SYSTEM:
                    requests += re.findall(r'RUN\+?="[^"]*systemctl [^"]*?(\S+\.service)"', text)
                for names in requests:
                    for name in names.split():
                        yield self.canonical(re.sub(r"@.*(?=\.)", "@", name)), f"udev:{path.name}"

    def installed(self) -> list[str]:
        """Every unit name that a file or link of the root defines, masked ones and aliases included."""
        return sorted({path.name for directory in self.manager.directories for path in (self.root / directory).glob("*.*")
                       if UNIT_FILE.fullmatch(path.name) and (path.is_symlink() or path.is_file())})
