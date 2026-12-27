"""Check one acquired object: its bytes, its signature and what its archive says about itself.

The trust anchor is the lock: it pins the keyring package by digest. Signatures are checked with GnuPG and the trust
model that pacman-key sets up from that keyring. No key is added to it. See docs/architecture/image-input-admission.md.
"""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
import base64
import shutil
import subprocess
import tarfile
import tempfile

from .acquire import Object, file_digest
from .archives import contents, information
from .documents import Diagnostic, canonical_bytes, pointer, refuse, sha256
from .lock import Lock, Package

KEYRINGS = "usr/share/pacman/keyrings/"
# pacman's SigLevel for the image: packages need a signature, and an index has only its pinned digest.
POLICY = "Required DatabaseOptional"
RULES = 1  # raise it when a rule below changes, so that older proofs stop counting
SIGNED = ("artifact", "package")  # classes of sources that need a signature


@dataclass(frozen=True)
class Proof:
    """The result of one verification. It holds for these identities only."""
    object: str  # the digest of the bytes that were checked
    source: str  # index, artifact or package
    policy: str  # the revision of the policy
    state: str  # verified, unverified, rejected, content-mismatch or missing
    code: str | None = None  # why it is not verified
    detail: str | None = None
    signature: str | None = None  # the digest of the signature
    signer: str | None = None  # the fingerprint of the primary key

    @property
    def identity(self) -> str:
        return sha256(canonical_bytes(asdict(self)))


def keyring_package(lock: Lock) -> Package:
    return next(package for package in lock.packages
                if (package.target, package.name) == ("build", lock.verification.keyring))


def policy_revision(lock: Lock) -> str:
    if lock.verification.policy != POLICY:
        raise refuse("unsupported-policy", "/verification/policy", f"only {POLICY!r} is implemented")
    return sha256(canonical_bytes({
        "rules": RULES, "policy": lock.verification.policy, "keyring": keyring_package(lock).digest,
        "keys": {artifact.role: artifact.signature.key for artifact in lock.artifacts}}))


class Keyring:
    """A throwaway GnuPG home, filled the way pacman-key does it. Use it in a "with" block."""

    def __init__(self, package: Path):
        try:
            files = {name.removeprefix(KEYRINGS): data for name, data in contents(package, KEYRINGS).items()}
        except (tarfile.TarError, EOFError) as error:
            raise refuse("unreadable-archive", "/verification/keyring", f"{type(error).__name__}: {error}") from error
        self.keys = b"".join(data for name, data in files.items() if name.endswith(".gpg"))
        self.trusted, self.revoked = (
            [line.partition(b":")[0].decode() for name, data in files.items() if name.endswith(suffix)
             for line in data.splitlines() if line.strip()] for suffix in ("-trusted", "-revoked"))
        if not self.keys or not self.trusted:
            raise refuse("missing-keyring", "/verification/keyring", "the locked package holds no trusted keys")

    def __enter__(self):
        self.home = tempfile.mkdtemp(prefix="ferox-gpg-")
        # A key of this home vouches for the keyring's main keys. Three of those have to vouch for a packager.
        try:
            self.gpg("--import", data=self.keys, setup="import keys")
            self.gpg("--passphrase", "", "--quick-gen-key", "ferox-local", "ed25519", "cert", "never",
                     setup="create local certification key")
            for key in self.trusted:
                self.gpg("--yes", "--local-user", "ferox-local", "--quick-lsign-key", key, setup="certify main key")
            self.gpg("--import-ownertrust", data="".join(f"{key}:4:\n" for key in self.trusted).encode(),
                     setup="import ownertrust")
            self.gpg("--check-trustdb", setup="check trust database")
        except BaseException:
            # A failed __enter__ does not get an automatic __exit__ from Python.
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *arguments):
        try:
            subprocess.run(["gpgconf", "--homedir", self.home, "--kill", "all"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass  # best effort to stop the agent; do not lose the original refusal
        finally:
            shutil.rmtree(self.home, ignore_errors=True)

    def gpg(self, *arguments: str | Path, data: bytes = b"", setup: str | None = None) -> list[list[str]]:
        """Verify by status lines as before, but require successful keyring preparation before checking signatures."""
        try:
            run = subprocess.run(["gpg", "--homedir", self.home, "--batch", "--no-auto-key-retrieve", "--status-fd", "1",
                                  "--pinentry-mode", "loopback", *arguments], input=data, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, check=False)
        except OSError:
            if setup is None:
                raise
            raise refuse("keyring-setup-failed", "/verification/keyring", f"{setup}: cannot start GnuPG") from None
        statuses = [line.split()[1:] for line in run.stdout.decode("utf-8", "replace").splitlines()
                    if line.startswith("[GNUPG:] ")]
        if setup is not None:
            errors = sorted({entry[0] for entry in statuses if entry}
                            & {"ERROR", "FAILURE", "IMPORT_PROBLEM", "KEY_NOT_CREATED", "NODATA"})
            if run.returncode or errors:
                # Do not persist raw tool output, key material, or private home paths in an admission diagnostic.
                detail = f"exit {run.returncode}" + (f"; status {', '.join(errors)}" if errors else "")
                raise refuse("keyring-setup-failed", "/verification/keyring", f"{setup}: GnuPG {detail}")
        return statuses

    def check(self, file: Path, signature: bytes,
              required_key: str | None = None) -> tuple[str | None, str, str | None]:
        """Return why the signature does not count (or None), an explanation, and the signer."""
        proof = Path(self.home) / "signature"
        proof.write_bytes(signature)
        status = {}
        for word, *values in self.gpg("--verify", "--", proof, file):
            status.setdefault(word, []).append(values)
        valid = status.get("VALIDSIG", [])
        signer = valid[0][-1] if len(valid) == 1 else None
        for word, code, text in (
                ("BADSIG", "bad-signature", "the signature is for other bytes"),
                ("NO_PUBKEY", "unknown-key", "the locked keyring does not have the key"),
                ("EXPKEYSIG", "expired-key", "the key has expired"),
                ("EXPSIG", "expired-signature", "the signature has expired"),
                ("REVKEYSIG", "revoked-key", "the key was revoked")):
            if word in status:
                return code, f"{text}: {status[word][0][0]}", signer
        if len(status.get("GOODSIG", [])) != 1 or signer is None:
            return "unreadable-signature", "there is not exactly one signature", None
        if signer in self.revoked:
            return "revoked-key", f"the keyring lists the key as revoked: {signer}", signer
        if required_key:
            return (None, "good, by the locked key", signer) if signer == required_key else (
                "wrong-key", f"the lock names the key {required_key}", signer)
        if not {"TRUST_FULLY", "TRUST_ULTIMATE"} & status.keys():
            return "untrusted-key", f"too few main keys vouch for {signer}", signer
        return None, "good, by a trusted packager", signer


def wrong_bytes(lock: Lock, item: Object, file: Path) -> Proof | None:
    """Compare a file with its locked digest. Returns None when it is that object."""
    if not file.is_file():
        return Proof(item.digest, item.kind, policy_revision(lock), "missing", "missing-object",
                     "there is no such file")
    found = file_digest(file)
    if found == item.digest:
        return None
    return Proof(found, item.kind, policy_revision(lock), "content-mismatch", "content-mismatch",
                 f"the file has {found}, not {item.digest}")


def verify(lock: Lock, item: Object, file: Path, signature: bytes | None, keyring: Keyring | None) -> Proof:
    """Check the bytes first: a signature says nothing about an object that is not the locked one."""
    if failure := wrong_bytes(lock, item, file):
        return failure
    found, policy = item.digest, policy_revision(lock)
    if item.kind not in SIGNED:
        return Proof(found, item.kind, policy, "verified", detail="the pinned digest")
    if signature is None or keyring is None:
        lacking = "the source has no signature" if keyring else "there is no verified keyring to check it with"
        return Proof(found, item.kind, policy, "unverified", "missing-verification-material", lacking,
                     signature and sha256(signature))
    required = {f"artifact:{artifact.role}": artifact.signature.key for artifact in lock.artifacts}.get(item.users[0])
    code, detail, signer = keyring.check(file, signature, required)
    return Proof(found, item.kind, policy, "rejected" if code else "verified", code, detail, sha256(signature), signer)


def package_signature(fields: Mapping[str, list[str]] | None) -> bytes | None:
    """The detached signature that the pinned index holds for a package."""
    encoded = (fields or {}).get("%PGPSIG%")
    return base64.b64decode("".join(encoded)) if encoded else None


def reconcile_archive(lock: Lock, key: str, file: Path) -> list[Diagnostic]:
    """Compare what the lock declares about a package with what its archive says. File names prove nothing."""
    number, package = next((number, package) for number, package in enumerate(lock.packages) if package.key == key)
    info = information(file, ".PKGINFO")
    archive = {"name": info.get("pkgname"), "version": info.get("pkgver"), "architecture": info.get("arch"),
               "base": info.get("pkgbase")}
    return [Diagnostic("archive-mismatch", pointer("packages", number, field),
                       f"the lock says {getattr(package, field)}, the archive says {' and '.join(values or ['none'])}",
                       subject=key) for field, values in archive.items() if values != [getattr(package, field)]]
