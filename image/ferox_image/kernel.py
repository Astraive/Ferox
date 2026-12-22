"""The reviewed kernel: its origin, its configuration, and what Ferox needs from it.

See docs/architecture/kernel-baseline.md. The records in image/kernel/ are read here; nothing is looked up.
"""
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
import re
import zlib

from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, pointer, refuse, sha256
from .lock import DISPOSITIONS, FILENAME, MISSING, NAME, RELATIVE_PATH, VERSION, Fields, Lock, Package, check_unique

BASELINE = "ferox-kernel-baseline"
REVIEW = "ferox-kernel-review"
DIFFERENCES = "ferox-kernel-config-differences"
OPTION = r"CONFIG_[A-Za-z0-9_]+"
# Without these there is a release label, but no source behind it.
PROVENANCE = ("package", "recipe", "sources", "tree", "configuration", "review")


@dataclass(frozen=True)
class KernelPackage:
    key: str  # of the package in the input lock
    version: str
    filename: str
    digest: str


@dataclass(frozen=True)
class Build:
    release: str  # uname -r; two different builds can share it
    version: str  # the version text in the boot image, with its builder and time
    compiler: str
    kernel: str  # digest of the boot image
    vermagic: str
    modules: int
    moduleOrder: str
    builtinModules: str


@dataclass(frozen=True)
class KernelRecipe:
    locator: str
    revision: str
    digest: str


@dataclass(frozen=True)
class Source:
    role: str
    locator: str
    digest: str
    repository: str
    revision: str  # the commit whose tree the file gives
    key: str  # of the signature that was checked


@dataclass(frozen=True)
class Configuration:
    digest: str
    origin: tuple[str, ...]


@dataclass(frozen=True)
class Review:
    method: str
    procedure: str


@dataclass(frozen=True)
class Baseline:
    build: Build
    package: KernelPackage
    recipe: KernelRecipe
    sources: tuple[Source, ...]  # in the order they are applied
    tree: str  # the source tree after them, see kernel_patches.tree_digest
    configuration: Configuration
    review: Review
    derivedFrom: str | None = None  # the identity of the baseline that a local build started from

    @property
    def content(self) -> str:
        """What was compiled: the source tree and the configuration."""
        return sha256(canonical_bytes([self.tree, self.configuration.digest]))

    @property
    def identity(self) -> str:
        """What came out: this one build. The review text does not count."""
        value = asdict(self)
        del value["review"]
        return sha256(canonical_bytes(value))


def envelope(data: bytes, kind: str) -> dict:
    value = parse_json(data)
    if not isinstance(value, dict) or value.get("kind") != kind:
        raise refuse("unknown-kind", "/kind", f"must be {kind!r}")
    if type(value.get("schemaVersion")) is not int or value["schemaVersion"] != 1:
        raise refuse("unsupported-schema-version", "/schemaVersion", "this reader knows 1")
    return value


def decode_baseline(data: bytes) -> Baseline:
    value = envelope(data, BASELINE)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion build", " ".join((*PROVENANCE, "derivedFrom")))
    for part in PROVENANCE:
        if not value.get(part):
            top.wrong("unresolved-provenance", part, "a release label does not say which source and build this is")

    def part(name: str, required: str) -> Fields:
        return Fields(found, value.get(name) or MISSING, (name,), required)

    build = part("build", "release version compiler kernel vermagic modules moduleOrder builtinModules")
    modules = build.value.get("modules", 0)
    if type(modules) is not int or modules < 0:
        build.wrong("wrong-type", "modules", "must be a whole number")
    package = part("package", "key version filename digest")
    recipe = part("recipe", "locator revision digest")
    configuration = part("configuration", "digest origin")
    review = part("review", "method procedure")
    sources = []
    for number, item in enumerate(top.items("sources")):
        source = Fields(found, item, ("sources", number), "role locator digest repository revision key")
        sources.append(Source(source.text("role", NAME), source.text("locator"), source.digest("digest", "artifact"),
                              source.text("repository"), source.digest("revision", "recipe"),
                              source.text("key", r"[0-9A-F]{40}")))
    result = Baseline(
        build=Build(build.text("release", NAME), build.text("version"), build.text("compiler"),
                    build.digest("kernel", "artifact"),
                    build.text("vermagic"), modules, build.digest("moduleOrder", "artifact"),
                    build.digest("builtinModules", "artifact")),
        package=KernelPackage(package.text("key"), package.text("version", VERSION),
                              package.text("filename", FILENAME), package.digest("digest", "package")),
        recipe=KernelRecipe(recipe.text("locator"), recipe.digest("revision", "recipe"),
                            recipe.digest("digest", "artifact")),
        sources=tuple(sources), tree=top.digest("tree", "artifact"),
        configuration=Configuration(configuration.digest("digest", "artifact"), configuration.strings("origin")),
        review=Review(review.text("method"), review.text("procedure")),
        derivedFrom=top.digest("derivedFrom", "artifact") or None)
    if found:
        raise Refusal(found)
    return result


def compare(reviewed: Baseline, candidate: Baseline) -> dict:
    """Tell a candidate from the reviewed kernel by content and build, never by its version text.

    Another build is refused, unless it names the baseline it was derived from. A derivative stays a
    candidate of its own: it does not take over the review of the baseline.
    """
    result = {"sameVersionText": (candidate.build.release, candidate.package.version)
              == (reviewed.build.release, reviewed.package.version),
              "sameContent": candidate.content == reviewed.content,
              "sameBuild": candidate.identity == reviewed.identity}
    if result["sameBuild"]:
        return result | {"relation": "reviewed-baseline"}
    if candidate.derivedFrom != reviewed.identity:
        raise refuse("missing-derivation" if candidate.derivedFrom is None else "wrong-derivation", "/derivedFrom",
                     "this is another build than the reviewed baseline and does not say that it was made from it",
                     subject=candidate.identity, related=(reviewed.identity,))
    return result | {"relation": "derivative-needs-its-own-review"}


def locked_kernel(baseline: Baseline, lock: Lock) -> Package:
    """The lock's kernel, if it is the reviewed one. A newer package needs a new baseline, not an exception."""
    package = next((package for package in lock.packages if package.key == baseline.package.key), None)
    if package is None:
        raise refuse("missing-package", "/package/key", "the input lock has no such package",
                     subject=baseline.package.key)
    if (package.version, package.filename, package.digest) \
            != (baseline.package.version, baseline.package.filename, baseline.package.digest):
        raise refuse("new-baseline-review-required", "/package/digest",
                     f"the input lock has {package.version}; the reviewed kernel is {baseline.package.version}",
                     subject=package.key, related=(package.digest, baseline.package.digest))
    return package


# Configuration.

def read_options(data: bytes) -> dict[str, str]:
    """The options of a .config by name. An option that is not there has the value "n", like one that is not set."""
    options: dict[str, str] = {}
    for number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        if match := re.fullmatch(rf"({OPTION})=(.+)|# ({OPTION}) is not set", line):
            name, value = (match[1], match[2]) if match[1] else (match[3], "n")
            if name in options:
                raise refuse("duplicate-option", pointer(number), "the option is set twice", subject=name)
            options[name] = value
        elif line and not line.startswith("#"):
            raise refuse("invalid-configuration", pointer(number), f"{line!r} is not a configuration line")
    return options


def embedded_configuration(kernel: bytes) -> bytes:
    """The configuration that an uncompressed kernel carries for /proc/config.gz (CONFIG_IKCONFIG)."""
    start = kernel.find(b"IKCFG_ST")
    if start < 0:
        raise refuse("missing-configuration", "/", "the kernel does not carry its configuration")
    return zlib.decompressobj(31).decompress(kernel[start + 8:])


def bound_configuration(baseline: Baseline, data: bytes) -> dict[str, str]:
    """Read a configuration, but only the one the baseline's kernel was built with."""
    if sha256(data) != baseline.configuration.digest:
        raise refuse("unassociated-configuration", "/configuration/digest",
                     "nothing ties this configuration to the reviewed kernel; a matching version does not",
                     subject=sha256(data), related=(baseline.configuration.digest,))
    return read_options(data)


@dataclass(frozen=True)
class Difference:
    option: str
    default: str
    effective: str
    definition: str  # the Kconfig file that defines the option


@dataclass(frozen=True)
class Differences:
    default: str  # digest of the upstream default configuration
    effective: str
    rows: tuple[Difference, ...]


def make_differences(default: bytes, effective: bytes, definitions: Mapping[str, str]) -> Differences:
    before, after = read_options(default), read_options(effective)
    return Differences(sha256(default), sha256(effective), tuple(sorted(
        (Difference(name, before.get(name, "n"), after.get(name, "n"), definitions[name])
         for name in before.keys() | after.keys() if before.get(name, "n") != after.get(name, "n")),
        key=lambda row: (row.definition, row.option))))


def write_differences(differences: Differences) -> bytes:
    """One line per option below its Kconfig file, to keep a large list readable."""
    lines = [f"# {DIFFERENCES} 1", f"# default {differences.default}", f"# effective {differences.effective}"]
    definition = None
    for row in differences.rows:
        if row.definition != definition:
            definition = row.definition
            lines.append(definition)
        lines.append(f"\t{row.option}\t{row.default}\t{row.effective}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def read_differences(data: bytes) -> Differences:
    lines = data.decode("utf-8").splitlines()
    head = re.fullmatch(rf"# {DIFFERENCES} 1\n# default (sha256:[0-9a-f]{{64}})\n# effective (sha256:[0-9a-f]{{64}})",
                        "\n".join(lines[:3]))
    if not head:
        raise refuse("unknown-kind", pointer(1), f"must start as {DIFFERENCES} 1")
    rows, definition = [], ""
    for number, line in enumerate(lines[3:], 4):
        fields = line.split("\t")
        if len(fields) == 1:
            definition = line
        elif len(fields) == 4 and definition and not fields[0] and re.fullmatch(OPTION, fields[1]):
            rows.append(Difference(*fields[1:], definition))
        else:
            raise refuse("invalid-configuration", pointer(number), f"{line!r} is not a difference")
    return Differences(head[1], head[2], tuple(rows))


@dataclass(frozen=True)
class Facility:
    id: str
    purpose: str
    options: Mapping[str, str]
    modules: Mapping[str, str]  # for each option built as a module, its file in the package


@dataclass(frozen=True)
class Target:
    id: str
    configuration: str
    needs: tuple[str, ...]
    evidence: str


@dataclass(frozen=True)
class Exclusion:
    definitions: tuple[str, ...]  # Kconfig files, or directories that end with a slash
    reason: str


@dataclass(frozen=True)
class Override:
    """A local change of one option. Exactly one of consumer and exclusion says why."""
    option: str
    value: str
    consumer: str | None
    exclusion: str | None


@dataclass(frozen=True)
class Item:
    """One thing that belongs to the kernel, as the redistribution review sees it."""
    id: str
    identity: str
    shipped: bool
    license: str
    correspondingSource: tuple[str, ...]  # ids of the items that are its source
    disposition: str
    review: str | None


@dataclass(frozen=True)
class KernelReview:
    configuration: str  # the digest that was reviewed
    default: str
    facilities: tuple[Facility, ...]
    targets: tuple[Target, ...]
    exclusions: tuple[Exclusion, ...]
    overrides: tuple[Override, ...]
    evidence: Mapping[str, str]  # results by the digest of the kernel package they were observed with
    distribution: tuple[Item, ...]
    open: tuple[Mapping[str, str], ...]


def decode_review(data: bytes) -> KernelReview:
    value = envelope(data, REVIEW)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion configuration default facilities targets exclusions overrides "
                 "evidence distribution open")

    def rows(name: str, required: str, optional: str = "") -> list[Fields]:
        return [Fields(found, item, (name, number), required, optional,
                       subject=(item.get("id") or item.get("option")) if isinstance(item, dict) else None)
                for number, item in enumerate(top.items(name))]

    result = KernelReview(
        configuration=top.digest("configuration", "artifact"), default=top.digest("default", "artifact"),
        facilities=tuple(Facility(row.text("id", NAME), row.text("purpose"), option_values(row, "options"),
                                  option_values(row, "modules", RELATIVE_PATH))
                         for row in rows("facilities", "id purpose options", "modules")),
        targets=tuple(Target(row.text("id", NAME), row.text("configuration"), row.names("needs"), row.text("evidence"))
                      for row in rows("targets", "id configuration needs evidence")),
        exclusions=tuple(Exclusion(row.strings("definitions", RELATIVE_PATH), row.text("reason"))
                         for row in rows("exclusions", "definitions reason")),
        overrides=tuple(read_override(row) for row in rows("overrides", "option value", "consumer exclusion")),
        evidence={row.digest("package", "package"): row.text("result") for row in rows("evidence", "package result")},
        distribution=tuple(Item(row.text("id", NAME), row.digest("identity", "artifact"),
                                read_flag(row, "shipped"), row.text("license"),
                                row.names("correspondingSource"), row.text("disposition", choices=DISPOSITIONS),
                                row.optional_text("review"))
                           for row in rows("distribution", "id identity shipped license disposition",
                                           "correspondingSource review")),
        open=tuple({"question": row.text("question"), "rationale": row.text("rationale")}
                   for row in rows("open", "question rationale")))
    for name in ("facilities", "targets", "distribution"):
        check_unique(found, name, [(row.id, "") for row in getattr(result, name)])
    check_unique(found, "overrides", [(row.option, row.value) for row in result.overrides])
    for number, item in enumerate(result.distribution):
        if item.id in item.correspondingSource:
            found.append(Diagnostic("own-source", pointer("distribution", number, "correspondingSource"),
                                    "a binary is not its own source", subject=item.id))
    known = {facility.id for facility in result.facilities}
    for number, target in enumerate(result.targets):
        for name in sorted(set(target.needs) - known):
            found.append(Diagnostic("unknown-facility", pointer("targets", number, "needs"),
                                    "no facility has this name", subject=name))
    if found:
        raise Refusal(found)
    return result


def read_flag(row: Fields, key: str) -> bool:
    value = row.value.get(key, False)
    if type(value) is not bool:
        row.wrong("wrong-type", key, "must be true or false")
    return value is True


def read_override(row: Fields) -> Override:
    override = Override(row.text("option", OPTION), row.text("value"), row.optional_text("consumer"),
                        row.optional_text("exclusion"))
    if (override.consumer is None) == (override.exclusion is None):
        row.wrong("unexplained-override", "option", "must name either its consumer or its intentional exclusion")
    return override


def option_values(fields: Fields, key: str, pattern: str = r"\S(?:.*\S)?") -> dict[str, str]:
    value = fields.value.get(key, {})
    if not isinstance(value, dict) or not all(re.fullmatch(OPTION, name) and isinstance(item, str)
                                              and re.fullmatch(pattern, item) for name, item in value.items()):
        fields.wrong("invalid-value", key, "must give one text value for each CONFIG_ option")
        return {}
    return dict(sorted(value.items()))


@dataclass(frozen=True)
class Reason:
    option: str
    default: str
    effective: str
    kind: str  # "consumer" or "exclusion"
    names: tuple[str, ...]


def explain(differences: Differences, review: KernelReview) -> tuple[Reason, ...]:
    """Give every difference from the upstream default its reason; refuse the ones that have none.

    The exclusions were reviewed for one configuration. For any other one, only the options that still have
    the reviewed value are covered, and that is not known here: use explain_overrides for a local change.
    """
    if (differences.effective, differences.default) != (review.configuration, review.default):
        raise refuse("unreviewed-configuration", "/configuration", "the review is about other configurations",
                     subject=differences.effective, related=(review.configuration,))
    consumers: dict[str, list[str]] = {}
    for facility in review.facilities:
        for option in facility.options:
            consumers.setdefault(option, []).append(facility.id)
    result, found = [], []
    for row in differences.rows:
        if row.option in consumers:
            kind, names = "consumer", tuple(consumers[row.option])
        else:
            kind, names = "exclusion", tuple(
                exclusion.reason for exclusion in review.exclusions if any(
                    row.definition == place or place.endswith("/") and row.definition.startswith(place)
                    for place in exclusion.definitions))[:1]
        if not names:
            found.append(Diagnostic("unexplained-difference", pointer("exclusions"),
                                    f"{row.default} became {row.effective}, but no facility or exclusion covers "
                                    f"{row.definition}", subject=row.option))
        result.append(Reason(row.option, row.default, row.effective, kind, names))
    if found:
        raise Refusal(found)
    return tuple(result)


def explain_overrides(reviewed: Mapping[str, str], proposed: Mapping[str, str],
                      overrides: Iterable[Override]) -> tuple[Reason, ...]:
    """Compare a proposed configuration with the reviewed one. Every changed option needs its own entry."""
    entries = {override.option: override for override in overrides}
    result, found = [], []
    for option in sorted(reviewed.keys() | proposed.keys() | entries.keys()):
        before, after = reviewed.get(option, "n"), proposed.get(option, "n")
        entry = entries.get(option)
        if entry and entry.value != after:
            found.append(Diagnostic("override-mismatch", pointer("overrides"),
                                    f"the entry says {entry.value}, the configuration has {after}", subject=option))
        elif entry is None and before != after:
            found.append(Diagnostic("unexplained-difference", pointer("overrides"),
                                    f"{before} became {after} without an entry", subject=option))
        elif entry:
            result.append(Reason(option, before, after, "consumer" if entry.consumer else "exclusion",
                                 (entry.consumer or entry.exclusion,)))
    if found:
        raise Refusal(found)
    return tuple(result)


def trace(review: KernelReview, options: Mapping[str, str], target: str) -> dict:
    """Follow one target to the options and module files it needs. A target without a row stays unverified."""
    row = next((row for row in review.targets if row.id == target), None)
    if row is None:
        return {"target": target, "state": "unverified", "reason": "no reviewed target row has this name"}
    facilities = {facility.id: facility for facility in review.facilities}
    found, needs = [], {}
    for name in row.needs:
        facility = facilities[name]
        for option, value in facility.options.items():
            if options.get(option, "n") != value:
                found.append(Diagnostic("missing-facility", pointer("facilities", name, "options"),
                                        f"needs {value}, the configuration has {options.get(option, 'n')}",
                                        subject=option, related=(target,)))
            if value == "m" and option not in facility.modules:
                found.append(Diagnostic("missing-module", pointer("facilities", name, "modules"),
                                        "is built as a module, but its file is not named", subject=option,
                                        related=(target,)))
        needs[name] = {option: facility.modules.get(option, "built in" if value == "y" else value)
                       for option, value in facility.options.items()}
    if found:
        raise Refusal(found)
    return {"target": target, "state": "traceable", "evidence": row.evidence, "needs": needs}


def distribution_worksheet(baseline: Baseline, review: KernelReview) -> dict:
    """Join the baseline's parts to their redistribution entries, and list what a person still has to decide.

    The source that goes with the kernel is known: it is every other part of the baseline, and the license text. So
    each part that the kernel's entry does not name is an obligation of its own.
    """
    items = {item.id: item for item in review.distribution}
    parts = {"kernel-package": baseline.package.digest, "configuration": baseline.configuration.digest,
             "recipe": baseline.recipe.digest, **{source.role: source.digest for source in baseline.sources}}
    found = [Diagnostic("missing-disposition" if name not in items else "identity-mismatch", pointer("distribution"),
                        "the reviewed kernel has this part, but the worksheet does not have it", subject=name,
                        related=(digest,))
             for name, digest in parts.items() if name not in items or items[name].identity != digest]
    if found:
        raise Refusal(found)
    package = items["kernel-package"]
    if not package.shipped:
        raise refuse("conflicting-entry", "/distribution", "an image holds the kernel, so its entry must say shipped",
                     subject=package.id)
    needed = [name for name in (*parts, "license-text") if name != package.id]
    obligations = [{"item": package.id, "missing": f"corresponding source {name}", "decision": "human-review"}
                   for name in needed if name not in package.correspondingSource]
    for item in review.distribution:
        if item is not package and item.shipped and item.license.startswith("GPL-") and not item.correspondingSource:
            obligations.append({"item": item.id, "missing": "corresponding source", "decision": "human-review"})
        obligations += [{"item": item.id, "missing": f"source item {name}", "decision": "human-review"}
                        for name in item.correspondingSource if name not in items]
        if item.disposition == "unreviewed" or item.review is None:
            obligations.append({"item": item.id, "missing": "review", "decision": "human-review"})
    return {"items": [asdict(item) for item in review.distribution], "obligations": obligations}
