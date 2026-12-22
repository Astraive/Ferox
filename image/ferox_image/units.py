"""What systemd would start from a root directory, worked out from its unit files alone."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
import configparser
import re

from .documents import refuse

UNIT_DIRECTORIES = ("etc/systemd/system", "usr/local/lib/systemd/system", "usr/lib/systemd/system")
BUS_SERVICES = "usr/share/dbus-1/system-services"
UDEV_RULES = ("etc/udev/rules.d", "usr/lib/udev/rules.d")
MAX_LINKS = 8
REQUIRED = ("Requires", "Requisite", "BindsTo")
WANTED = ("Wants", "Upholds")
# A unit of these types starts another one later, without that one being enabled.
TRIGGERS = (".socket", ".timer", ".path", ".automount")
# systemd makes these itself, so they need no file.
RUNTIME = (".slice", ".device", ".scope")
UNIT_FILE = re.compile(r".+\.(?:service|socket|timer|path|target|mount|automount|swap|slice)")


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
    """The units of one root. `generated` names what generators add at boot: unit -> units it wants."""

    def __init__(self, root: Path, generated: Mapping[str, Iterable[str]] | None = None):
        self.root = root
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
            for directory in UNIT_DIRECTORIES:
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
        for directory in reversed(UNIT_DIRECTORIES):
            for owner in (suffix(name)[1:], *self._names(name)):
                for path in (self.root / directory / f"{owner}.d").glob("*.conf"):
                    found[path.name] = path
        return [found[key] for key in sorted(found)]

    def _linked(self, name: str, kind: str) -> set[str]:
        return {path.name for directory in UNIT_DIRECTORIES for owner in self._names(name)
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
            unit.required.add("sysinit.target")
            unit.after |= {"sysinit.target"} | ({"basic.target"} if kind == ".service" else set())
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

    def indirect(self, started: Mapping[str, Edge]) -> dict[str, list[str]]:
        """Units that can start later by themselves, each with what starts it: units, bus names and udev rules."""
        found: dict[str, set[str]] = {}
        programs: dict[str, set[str]] = {}
        for name in started:
            unit = self.unit(name)
            other = self.triggered(unit)
            if other and self.unit(other).state != "masked":
                found.setdefault(other, set()).add(name)
        for path in sorted((self.root / BUS_SERVICES).glob("*.service")):
            entry = configparser.ConfigParser(interpolation=None, strict=False)
            entry.read_string(path.read_text(encoding="utf-8"))
            service = entry["D-BUS Service"]
            program, name = service["Exec"].split()[0], service.get("SystemdService")
            if name and self.unit(name).state == "loaded":
                found.setdefault(self.canonical(name), set()).add(f"bus:{service['Name']}")
            elif not name and Path(program).name != "false":  # the bus itself starts this program
                programs.setdefault(f"program:{program}", set()).add(f"bus:{service['Name']}")
        for directory in UDEV_RULES:
            for path in sorted((self.root / directory).glob("*.rules")):
                text = path.read_text(encoding="utf-8")
                for names in (*re.findall(r'ENV\{SYSTEMD_WANTS\}\s*\+?=\s*"([^"]+)"', text),
                              *re.findall(r'RUN\+?="[^"]*systemctl [^"]*?(\S+\.service)"', text)):
                    for name in names.split():
                        name = self.canonical(re.sub(r"@.*(?=\.)", "@", name))
                        if self.unit(name).state != "masked":
                            found.setdefault(name, set()).add(f"udev:{path.name}")
        # A triggered unit brings its own requests along.
        started = set(started)
        for name in list(found):
            for other in self.started(name).keys() - started - found.keys():
                if suffix(other) not in RUNTIME:
                    found[other] = {name}
        return {name: sorted(sources) for name, sources in sorted((found | programs).items())}

    def installed(self) -> list[str]:
        """Every unit name that a file or link of the root defines, masked ones and aliases included."""
        return sorted({path.name for directory in UNIT_DIRECTORIES for path in (self.root / directory).glob("*.*")
                       if UNIT_FILE.fullmatch(path.name) and (path.is_symlink() or path.is_file())})
