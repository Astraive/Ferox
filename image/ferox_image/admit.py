"""Turn a verified store into the input directory of one build, all or nothing.

The directory holds the locked files under their own names and a marker, admission.json. The marker names the lock and
the proof of every file. It is written last, and the directory gets its name only after that, so a stopped or failed
run leaves nothing that a build could take for a complete set.
"""
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import shutil
import tarfile

from .acquire import Object, Store, everything_below, objects_of
from .documents import Diagnostic, Refusal, parse_json, pointer, refuse, sha256
from .lock import Lock, Package, dependents
from .resolve import read_indexes
from .verify import (
    Keyring, Proof, keyring_package, package_signature, policy_revision, reconcile_archive, verify, wrong_bytes)

MARKER = "admission.json"
UNREADABLE = (tarfile.TarError, EOFError, LookupError, ValueError)  # what a malformed archive or index raises
DIRECTORIES = {"index": "index", "artifact": "artifacts", "signature": "artifacts", "package": "packages"}


@dataclass(frozen=True)
class Admission:
    lock: Lock
    policy: str
    proofs: Mapping[str, Proof]  # by the key of each locked record; records that share a file share the proof
    findings: tuple[Diagnostic, ...]

    @property
    def inputs(self) -> list[dict]:
        """Each locked record with its state, and the proofs it and its direct prerequisites rest on."""
        failed = {item.subject for item in self.findings}
        for key, proof in self.proofs.items():
            if proof.state != "verified":
                failed.add(key)
        blockers: dict[str, set[str]] = {}
        for package in self.lock.packages:
            if package.key in failed or package.key not in self.proofs:
                for user in dependents(self.lock, [package]):
                    blockers.setdefault(user, set()).add(package.key)
        keys = {(package.target, package.name): package.key for package in self.lock.packages}
        needs = {package.key: [keys[package.target, name] for name in package.requires]
                 for package in self.lock.packages}
        return [{"key": key,
                 "state": "unchecked" if key not in self.proofs else "failed" if key in failed else
                          "blocked" if key in blockers else "admitted",
                 "proof": self.proofs[key].identity if key in self.proofs else None,
                 "prerequisites": {need: self.proofs[need].identity if need in self.proofs else None
                                   for need in needs.get(key, [])},
                 "blockedBy": sorted(blockers.get(key, ()))} for key in required(self.lock)]

    @property
    def complete(self) -> bool:
        return not self.findings and all(row["state"] == "admitted" for row in self.inputs)

    def report(self) -> dict:
        return {"kind": "ferox-input-admission", "schemaVersion": 1, "lock": self.lock.identity,
                "policy": self.policy, "state": "admitted" if self.complete else "refused", "inputs": self.inputs,
                "proofs": {proof.identity: asdict(proof) for proof in self.proofs.values()},
                "findings": [asdict(item) for item in self.findings]}


def required(lock: Lock) -> list[str]:
    return [user for item in objects_of(lock) if item.kind != "signature" for user in item.users]


def admit(lock: Lock, store: Store, tell: Callable[[str], None] = lambda message: None) -> Admission:
    """Check every object again, also those that were admitted before. The store may have changed since."""
    policy = policy_revision(lock)
    objects = {user: item for item in objects_of(lock) for user in item.users}
    proofs: dict[str, Proof] = {}
    findings: list[Diagnostic] = []

    def check(item: Object, signature: bytes | None = None, keyring: Keyring | None = None) -> bool:
        proof = verify(lock, item, store.path(item), signature, keyring)
        tell(f"{proof.state}: {item.filename}")
        proofs.update(dict.fromkeys(item.users, proof))
        if proof.state != "verified":
            findings.extend(Diagnostic(proof.code, item.path, f"{item.filename}: {proof.detail}", subject=user)
                            for user in item.users)
        return proof.state == "verified"

    entries: dict[str, dict] = {}
    indexes = [objects[f"index:{index.repository}"] for index in lock.snapshot.indexes]
    if all([check(item) for item in indexes]):
        try:
            entries = read_indexes(lock.snapshot, {item.users[0].partition(":")[2]: store.path(item).read_bytes()
                                                   for item in indexes})
        except UNREADABLE as error:
            findings.append(Diagnostic("unreadable-catalog", "/snapshot/indexes", f"{type(error).__name__}: {error}"))
    signatures = {package.key: package_signature(entries.get(package.repository, {}).get(package.name))
                  for package in lock.packages}
    for artifact in lock.artifacts:
        file = store.path(objects[f"signature:{artifact.role}"])
        signatures[f"artifact:{artifact.role}"] = file.read_bytes() if file.is_file() else None

    keys = objects[keyring_package(lock).key]
    pending = [item for item in dict.fromkeys(objects.values()) if item.kind in ("artifact", "package")]
    # The lock pins the bytes of the keyring package. Without those bytes no signature can be judged.
    file = store.path(keys)
    if wrong_bytes(lock, keys, file) is None:
        with Keyring(file) as keyring:
            for item in pending:
                if check(item, signatures[item.users[0]], keyring) and item.kind == "package":
                    for user in item.users:
                        try:
                            findings.extend(reconcile_archive(lock, user, store.path(item)))
                        except UNREADABLE as error:
                            findings.append(Diagnostic("unreadable-archive", item.path, f"{item.filename}: "
                                                       f"{type(error).__name__}: {error}", subject=user))
    else:
        for item in pending:
            check(item, signatures[item.users[0]])
    return Admission(lock, policy, proofs, tuple(findings))


def bind(lock: Lock, key: str, item: Object, proof: Proof) -> list[Diagnostic]:
    """A valid proof only counts for the object and the policy that it names."""
    wrong = {"object": (proof.object, item.digest), "source": (proof.source, item.kind),
             "policy": (proof.policy, policy_revision(lock)), "state": (proof.state, "verified")}
    return [Diagnostic("unbound-proof", item.path, f"the proof has the {field} {found}, not {expected}", subject=key)
            for field, (found, expected) in wrong.items() if found != expected]


def place(item: Object) -> str:
    return f"{DIRECTORIES[item.kind]}/{item.filename}"


def publish(admission: Admission, store: Store, output: Path) -> None:
    """Write the input directory. Refuses unless every locked record was checked and admitted."""
    if not admission.complete:
        left = [Diagnostic("incomplete-admission", "/", f"it is {row['state']}", subject=row["key"],
                           related=tuple(row["blockedBy"]))
                for row in admission.inputs if row["state"] in ("blocked", "unchecked")]
        raise Refusal([*admission.findings, *left])
    if output.exists():
        raise refuse("existing-output", "/", f"{output} exists; an old set must not pass for a new one")
    part = output.with_name(output.name + ".part")
    try:
        part.mkdir(parents=True)
    except FileExistsError as error:
        raise refuse("existing-output", "/", f"{part} exists; delete it if it is from a stopped run") from error
    try:
        for item in objects_of(admission.lock):
            target = part / place(item)
            target.parent.mkdir(exist_ok=True)
            try:
                os.link(store.path(item), target)
            except OSError:  # another file system
                shutil.copyfile(store.path(item), target)
        for package, signature in signatures(admission.lock, part).items():
            if signature:  # check() refuses the directory without one
                (part / f"packages/{package.filename}.sig").write_bytes(signature)
        (part / MARKER).write_text(json.dumps(admission.report(), ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")
        # Nothing that uses the inputs has a reason to write to them. In the store they are the same files.
        for path in part.rglob("*"):
            if path.is_file():
                path.chmod(0o444)
        check(admission.lock, part)
        os.replace(part, output)
    except BaseException:
        shutil.rmtree(part)
        raise


def check(lock: Lock, directory: Path) -> int:
    """Check an input directory again right before it is used. Returns the number of files."""
    marker = directory / MARKER
    if not marker.is_file():
        raise refuse("incomplete-admission", "/", f"{directory} has no {MARKER}, so nothing says it is complete")
    report = parse_json(marker.read_bytes())
    try:
        if report["lock"] != lock.identity or report["state"] != "admitted":
            raise refuse("other-lock", "/lock", f"it says {report['state']} for {report['lock']}, not {lock.identity}")
        proofs = {row["key"]: Proof(**report["proofs"][row["proof"]]) for row in report["inputs"]}
    except (KeyError, TypeError) as error:
        raise refuse("unreadable-marker", "/", f"{marker}: {type(error).__name__}: {error}") from error
    objects = objects_of(lock)
    found: list[Diagnostic] = []
    for item in objects:
        if item.kind == "signature":
            continue
        file = directory / place(item)
        for user in item.users:
            if user not in proofs:
                found.append(Diagnostic("incomplete-admission", item.path, "there is no proof", subject=user))
            else:
                found += bind(lock, user, item, proofs[user])
        if failure := wrong_bytes(lock, item, file):
            found.append(Diagnostic("invalid-input", item.path, f"{place(item)}: {failure.detail}",
                                    subject=item.users[0], related=item.users[1:]))
    expected = {MARKER, *map(place, objects), *(f"packages/{package.filename}.sig" for package in lock.packages)}
    for path in sorted(everything_below(directory)):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():  # its target is outside of what is checked here, and can change afterwards
            found.append(Diagnostic("unexpected-link", pointer(name), "an input directory holds no symbolic links"))
        elif not path.is_dir() and name not in expected:
            found.append(Diagnostic("unexpected-file", pointer(name), "the lock does not name it"))
    found += signature_problems(lock, directory, objects, proofs) if not found else []
    if found:
        raise Refusal(found)
    return len(expected) - 1


def signatures(lock: Lock, directory: Path) -> dict[Package, bytes | None]:
    """The signature of each package, from the pinned index of an input directory.

    It is also a file beside the package, because pacman uses a package from its cache only with that file.
    """
    entries = read_indexes(lock.snapshot, {item.users[0].partition(":")[2]: (directory / place(item)).read_bytes()
                                           for item in objects_of(lock) if item.kind == "index"})
    return {package: package_signature(entries[package.repository].get(package.name)) for package in lock.packages}


def signature_problems(lock: Lock, directory: Path, objects: tuple[Object, ...],
                       proofs: Mapping[str, Proof]) -> list[Diagnostic]:
    """Each proof must be about the signature that is here, in the file beside the object and in the pinned index."""
    present = {}
    for package, signature in signatures(lock, directory).items():
        file = directory / f"packages/{package.filename}.sig"
        present[package.key] = signature if file.is_file() and file.read_bytes() == signature else None
    paths = {package.key: pointer("packages", number) for number, package in enumerate(lock.packages)}
    for item in objects:
        if item.kind == "signature":
            key = "artifact:" + item.users[0].partition(":")[2]
            file = directory / place(item)
            present[key], paths[key] = file.read_bytes() if file.is_file() else None, item.path
    return [Diagnostic("unbound-proof", paths[key], "the proof is about another signature", subject=key)
            for key, signature in present.items()
            if signature is None or sha256(signature) != proofs[key].signature]
