#!/usr/bin/env python3
"""Make tests/evidence/fixtures/input-mirror again: a tiny made-up archive with packages, indexes and signatures.

  python3 tests/evidence/make_input_mirror.py NEW_DIRECTORY

The keys exist only while this runs, so another run gives other signatures, digests and records. Unit tests use the
functions to make further packages and keys.
"""
from base64 import b64encode
from pathlib import Path
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile

import evidence  # noqa: F401  makes ferox_image importable

from ferox_image.documents import sha256
from ferox_image.lock import serialize
from ferox_image.resolve import build_lock

ORIGIN = "https://archive.example.invalid"
DAY, NEXT_DAY, RELEASE = "repos/2026/01/02", "repos/2026/01/03", "iso/2026.01.01"
KEYRINGS = "usr/share/pacman/keyrings"
RECIPE = {"revision": "git-sha1:" + "1" * 40, "digest": "sha256:" + "2" * 64}
POLICY = "Required DatabaseOptional"
REQUESTED = {"build": ("archlinux-keyring", "tool"), "image": ("app", "radio-firmware")}
RESOLVED = {"build": ["core/archlinux-keyring", "core/leaf", "extra/tool"],
            "image": ["core/app", "core/leaf", "core/view-basic", "extra/radio-firmware"]}


def tar(files: dict[str, bytes]) -> bytes:
    """An uncompressed archive with fixed metadata: compressors may give other bytes on another computer."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o644
            archive.addfile(member, io.BytesIO(data))
    return stream.getvalue()


class Keys:
    """Throwaway OpenPGP keys. Use it in a "with" block."""

    def __enter__(self):
        self.home = tempfile.mkdtemp(prefix="ferox-keys-")
        return self

    def __exit__(self, *arguments):
        subprocess.run(["gpgconf", "--homedir", self.home, "--kill", "all"], check=False)
        shutil.rmtree(self.home, ignore_errors=True)

    def gpg(self, *arguments: str, data: bytes = b"") -> bytes:
        return subprocess.run(["gpg", "--homedir", self.home, "--batch", "--quiet", "--pinentry-mode", "loopback",
                               "--passphrase", "", "--faked-system-time", "20260101T000000!", *arguments],
                              input=data, check=True, capture_output=True).stdout

    def new(self, name: str, certified_by: tuple[str, ...] = (), expires: str = "never") -> str:
        """Make a key and let others certify it. Returns its fingerprint."""
        self.gpg("--quick-gen-key", f"{name} (made-up test key)", "ed25519", "cert,sign", expires)
        listed = self.gpg("--with-colons", "--list-keys", name).decode().splitlines()
        key = next(line.split(":")[9] for line in listed if line.startswith("fpr:"))
        for other in certified_by:
            self.gpg("--yes", "--local-user", other, "--quick-sign-key", key)
        return key

    def sign(self, key: str, data: bytes) -> bytes:
        return self.gpg("--local-user", key, "--detach-sign", data=data)

    def keyring(self, keys: tuple[str, ...], trusted: tuple[str, ...], revoked: tuple[str, ...] = ()) -> dict:
        """The three files that archlinux-keyring installs for pacman-key."""
        return {f"{KEYRINGS}/archlinux.gpg": self.gpg("--export", *keys),
                f"{KEYRINGS}/archlinux-trusted": "".join(f"{key}:4:\n" for key in trusted).encode(),
                f"{KEYRINGS}/archlinux-revoked": "".join(f"{key}\n" for key in revoked).encode()}


def package(name: str, version: str, files: dict[str, bytes], architecture: str = "x86_64", base: str = "",
            license: str = "MIT", depends: tuple[str, ...] = (), provides: tuple[str, ...] = ()) -> dict:
    """A pacman package file, and what an index says about it."""
    info = [f"pkgname = {name}", f"pkgbase = {base or name}", f"pkgver = {version}", f"arch = {architecture}",
            f"license = {license}", *(f"depend = {item}" for item in depends),
            *(f"provides = {item}" for item in provides)]
    recipe = [f"pkgname = {name}", f"pkgbase = {base or name}", f"pkgver = {version}", f"pkgarch = {architecture}",
              f"pkgbuild_sha256sum = {sha256(f'recipe of {name} {version}'.encode()).partition(':')[2]}"]
    data = tar({".BUILDINFO": "\n".join(recipe).encode() + b"\n", ".PKGINFO": "\n".join(info).encode() + b"\n",
                **files})
    return {"data": data, "filename": f"{name}-{version}-{architecture}.pkg.tar", "fields": {
        "FILENAME": [f"{name}-{version}-{architecture}.pkg.tar"], "NAME": [name], "BASE": [base or name],
        "VERSION": [version], "CSIZE": [str(len(data))], "SHA256SUM": [sha256(data).partition(":")[2]],
        "LICENSE": [license], "ARCH": [architecture], "DEPENDS": list(depends), "PROVIDES": list(provides)}}


def signed(row: dict, signature: bytes) -> dict:
    return {**row, "fields": {**row["fields"], "PGPSIG": [b64encode(signature).decode()]}}


def index(rows: list[dict]) -> bytes:
    def description(fields):
        return "\n".join("\n".join((f"%{key}%", *values, "")) for key, values in fields.items() if values)

    return tar({f"{row['fields']['NAME'][0]}-{row['fields']['VERSION'][0]}/desc": description(row["fields"]).encode()
                for row in rows})


def write_day(root: Path, day: str, repositories: dict[str, list[dict]], only: list[dict] | None = None) -> dict:
    contents = {}
    for repository, rows in repositories.items():
        directory = root / day / repository / "os/x86_64"
        directory.mkdir(parents=True)
        for row in rows if only is None else only:
            (directory / row["filename"]).write_bytes(row["data"])
        contents[repository] = index(rows)
        (directory / f"{repository}.db").write_bytes(contents[repository])
    return contents


def make_lock(day: str, contents: dict[str, bytes], bootstrap: bytes, release_key: str) -> bytes:
    inputs = {
        "schemaVersion": 1,
        "architecture": "x86_64",
        "snapshot": {"date": day.removeprefix("repos/").replace("/", "-"), "indexes": [
            {"repository": repository, "url": f"{ORIGIN}/{day}/{repository}/os/x86_64/{repository}.db",
             "sha256": sha256(data).partition(":")[2]} for repository, data in contents.items()]},
        "bootstrap": {"release": "2026.01.01", "url": f"{ORIGIN}/{RELEASE}/bootstrap.tar",
                      "signatureUrl": f"{ORIGIN}/{RELEASE}/bootstrap.tar.sig",
                      "signingKeyFingerprint": release_key, "sha256": sha256(bootstrap).partition(":")[2]}}
    return serialize(build_lock(inputs, contents, REQUESTED, RESOLVED, RECIPE, POLICY))


def text(name: str) -> bytes:
    return f"Made-up content of {name}.\n".encode()


def main(root: Path) -> None:
    root.mkdir(parents=True)
    with Keys() as keys:
        masters = tuple(keys.new(f"master-{number}") for number in (1, 2, 3))
        packager, release = (keys.new(name, masters) for name in ("packager", "release"))
        stranger = keys.new("stranger")
        ring = keys.keyring((*masters, packager, release), masters)

        def ready(*arguments, **options):
            row = package(*arguments, **options)
            return signed(row, keys.sign(packager, row["data"]))

        def terms(name, file="LICENSE"):
            path = f"usr/share/licenses/{name}/{file}"
            return {path: text(path)}

        app = ready("app", "2.0-1", {"usr/bin/app": text("app"), **terms("app")}, depends=("view", "leaf>=1"))
        keyring = ready("archlinux-keyring", "20260101-1", ring, "any", license="GPL-3.0-or-later")
        basic = ready("view-basic", "1.1-2", {"usr/bin/view": text("view-basic"), **terms("view-basic")},
                      depends=("leaf",), provides=("view=1.1",))
        leaf = ready("leaf", "1-1", {"usr/lib/libleaf.so": text("leaf 1"), **terms("leaf")},
                     provides=("libleaf.so=1-64",))
        newer = ready("leaf", "2-1", {"usr/lib/libleaf.so": text("leaf 2"), **terms("leaf")},
                      provides=("libleaf.so=1-64",))
        fancy = ready("view-fancy", "7-1", {"usr/bin/view": text("view-fancy"), **terms("view-fancy")},
                      depends=("leaf",), provides=("view=7",))
        radio = ready("radio-firmware", "3-1", {
            "usr/lib/firmware/radio/a.bin": text("radio a"), "usr/lib/firmware/radio/b.bin": text("radio b"),
            **terms("radio-firmware", "NOTICE")}, "any", license="LicenseRef-radio")
        tool = ready("tool", "0.9-2", {"usr/bin/tool-helper": text("tool"), **terms("tool")}, depends=("leaf",))
        contents = write_day(root, DAY, {"core": [app, keyring, leaf, basic], "extra": [radio, tool, fancy]})
        # A day later the archive has moved on. Only what changed is here.
        write_day(root, NEXT_DAY, {"core": [app, keyring, newer, basic]}, only=[newer])

        bootstrap = tar({"root.x86_64/etc/os-release": b"ID=made-up\n"})
        (root / RELEASE).mkdir(parents=True)
        (root / RELEASE / "bootstrap.tar").write_bytes(bootstrap)
        (root / RELEASE / "bootstrap.tar.sig").write_bytes(keys.sign(release, bootstrap))
        # The right bytes, signed by a key that nobody vouches for.
        (root / "stranger").mkdir()
        (root / "stranger/app.sig").write_bytes(keys.sign(stranger, app["data"]))
        (root / "stranger/bootstrap.tar.sig").write_bytes(keys.sign(stranger, bootstrap))
        (root / "inputs.lock.json").write_bytes(make_lock(DAY, contents, bootstrap, release))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else sys.exit(__doc__))
