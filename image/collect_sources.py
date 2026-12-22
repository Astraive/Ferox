#!/usr/bin/env python3
"""Collect the source code of every package in an image, to publish beside the ISO.

    python3 image/collect_sources.py --lock packages.lock.json --cache PACKAGES --output DIR --version VERSION

The GPL and similar licenses ask whoever hands out binaries to hand out their source too; a link to Arch is
not enough. For each package this takes Arch's build recipe at the released version, proves with the binary
package's own record that it is the recipe the binary was built from, and downloads the sources the recipe
names, checked against the recipe's checksums. Nothing from a recipe is run.

DIR receives SOURCES.json and ferox-VERSION-sources-N.tar, each under GitHub's 2 GiB limit.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlsplit
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import time

PACKAGING = "https://gitlab.archlinux.org/archlinux/packaging/packages"
PART_BYTES = 1900 * 1024 ** 2
# makepkg's names, strongest first.
DIGESTS = {"b2sums": "blake2b", "sha512sums": "sha512", "sha384sums": "sha384", "sha256sums": "sha256",
           "sha224sums": "sha224", "sha1sums": "sha1", "md5sums": "md5"}
# A recipe that downloads more while it builds would leave the collection incomplete.
FETCHES = re.compile(r"^\s*(?:cargo (?:fetch|vendor)|go (?:mod|get)|npm |yarn |pnpm |pip |meson subprojects download|"
                     r"git clone|curl |wget )", re.MULTILINE)


class SourceError(Exception):
    pass


def run(*command, cwd=None, text=True):
    result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=text, check=False)
    if result.returncode:
        message = result.stderr if text else result.stderr.decode(errors="replace")
        raise SourceError(f"{' '.join(map(str, command[:4]))} failed: {message.strip()[-400:]}")
    return result.stdout


def retry(action, attempts=5):
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except SourceError:
            if attempt == attempts:
                raise
            time.sleep(attempt * 10)


def project_path(base: str) -> str:
    """Arch's own mapping of a package base to its repository name."""
    if base == "tree":
        return "unix-tree"
    path = re.sub(r"([a-zA-Z0-9]+)\+([a-zA-Z]+)", r"\1-\2", base)
    path = path.replace("+", "plus")
    path = re.sub(r"[^a-zA-Z0-9_\-.]", "-", path)
    return re.sub(r"[_\-]{2,}", "-", path)


def release_tag(version: str) -> str:
    return version.replace(":", "-").replace("~", ".")


def parse_srcinfo(text: str) -> dict[str, list[str]]:
    """Read the part of a .SRCINFO that holds for the whole package base, x86_64 lists included."""
    fields: dict[str, list[str]] = {}
    for line in text.splitlines():
        key, separator, value = (part.strip() for part in line.partition("="))
        if key == "pkgname":
            break
        if separator:
            fields.setdefault(key, []).append(value)
    return fields


def sources(fields: dict[str, list[str]]) -> list[tuple[str, dict[str, str]]]:
    """Pair each source with its checksums."""
    found = []
    for suffix in ("", "_x86_64"):
        entries = fields.get(f"source{suffix}", [])
        sums = {name: fields[name + suffix] for name in DIGESTS if name + suffix in fields}
        for name, values in sums.items():
            if len(values) != len(entries):
                raise SourceError(f"{name}{suffix} has {len(values)} entries for {len(entries)} sources")
        found += [(entry, {name: values[number] for name, values in sums.items() if values[number] != "SKIP"})
                  for number, entry in enumerate(entries)]
    return found


def parse_source(entry: str) -> dict:
    """Split makepkg's "name::vcs+url#fragment?query" notation."""
    name, separator, location = entry.partition("::")
    if not separator:
        name, location = "", entry
    if "://" not in location:
        return {"kind": "local", "name": location}
    fragment = ""
    kind = re.match(r"(git|svn|hg|bzr|fossil)\+|(git)://", location)
    if kind:
        location, _, fragment = location.removeprefix("git+").partition("#")
        location = location.partition("?")[0]
        fragment = fragment.partition("?")[0]
    if not name:
        name = unquote(urlsplit(location).path.rstrip("/").rsplit("/", 1)[-1])
        if kind:
            name = name.removesuffix(".git")
    if not name or "/" in name or name in (".", ".."):
        raise SourceError(f"no usable file name in {entry}")
    return {"kind": (kind[1] or kind[2]) if kind else "file", "name": name, "url": location, "fragment": fragment}


def check(path: Path, sums: dict[str, str]) -> str | None:
    """Verify a file against every checksum the recipe has; return the strongest one's name."""
    for name, expected in sums.items():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, DIGESTS[name]).hexdigest() != expected:
                raise SourceError(f"{path.name} does not match the recipe's {name}")
    return next(iter(sums), None)


def fetch_file(source: dict, target: Path) -> None:
    if urlsplit(source["url"]).scheme not in ("https", "http", "ftp"):
        raise SourceError(f"unsupported address {source['url']}")
    part = target.with_name(target.name + ".part")
    retry(lambda: run("curl", "--fail", "--silent", "--show-error", "--location", "--globoff", "--connect-timeout", "30",
                      "--speed-limit", "1000", "--speed-time", "60", "--output", part, "--", source["url"]))
    part.rename(target)


def fetch_git(source: dict, target: Path, scratch: Path, sums: dict[str, str]) -> tuple[str, str | None]:
    """Save the tree of one tag or commit as a tar file, made the way makepkg makes it for its checksum."""
    kind, _, revision = source["fragment"].partition("=")
    if kind not in ("tag", "commit") or not revision:
        raise SourceError(f"{source['url']} is not pinned to a tag or commit")
    clone = scratch / "git"
    local = f"refs/tags/{revision}" if kind == "tag" else revision

    def fetch(attempts, *arguments):
        shutil.rmtree(clone, ignore_errors=True)
        run("git", "init", "--quiet", "--bare", clone)
        retry(lambda: run("git", "-C", clone, "fetch", "--quiet", *arguments), attempts)
        run("git", "-C", clone, "-c", "core.abbrev=no", "archive", "--format=tar", f"--output={target}", local)
        return check(target, sums)

    try:
        checked = fetch(2, "--depth=1", "--no-tags", "--", source["url"], f"{local}:{local}" if kind == "tag" else local)
    except SourceError:
        # Not every server hands out a single commit, and some projects have git write a description of
        # the history into a file. Both need the whole history.
        checked = fetch(5, "--", source["url"], "+refs/heads/*:refs/remotes/all/*", "+refs/tags/*:refs/tags/*")
    commit = run("git", "-C", clone, "rev-parse", f"{local}^{{commit}}").strip()
    shutil.rmtree(clone)
    return commit, checked


def built_from(package_file: Path) -> str:
    """The digest of the recipe that a binary package was built from, by its own record."""
    record = run("tar", "--extract", "--zstd", "--to-stdout", "--file", package_file, ".BUILDINFO")
    match = re.search(r"^pkgbuild_sha256sum = ([0-9a-f]{64})$", record, re.MULTILINE)
    if not match:
        raise SourceError(f"{package_file.name} does not record its recipe")
    return match[1]


def collect(base: str, packages: list[dict], cache: Path, output: Path) -> dict:
    version = packages[0]["version"]
    name = f"{base}-{release_tag(version)}"
    directory, scratch = output / "tree" / name, output / "scratch" / name
    for path in (directory, scratch):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True)

    recipe = scratch / "recipe"
    url = f"{PACKAGING}/{project_path(base)}.git"
    retry(lambda: (shutil.rmtree(recipe, ignore_errors=True),
                   run("git", "clone", "--quiet", "--depth=1", "--branch", release_tag(version), "--", url, recipe)))
    pkgbuild = (recipe / "PKGBUILD").read_bytes()
    for package in packages:
        if built_from(cache / package["filename"]) != hashlib.sha256(pkgbuild).hexdigest():
            raise SourceError(f"{package['name']} was built from another recipe than {url} has at {release_tag(version)}")
    record = {"base": base, "version": version, "directory": name,
              "packages": [package["name"] for package in packages],
              "recipe": {"url": url, "commit": run("git", "-C", recipe, "rev-parse", "HEAD").strip()}, "files": []}
    shutil.copytree(recipe, directory / "recipe", ignore=shutil.ignore_patterns(".git"), symlinks=True)

    if FETCHES.search(pkgbuild.decode()):
        record["note"] = "the recipe seems to download more while it builds"
    for entry, sums in sources(parse_srcinfo((recipe / ".SRCINFO").read_text(encoding="utf-8"))):
        source = parse_source(entry)
        if source["kind"] == "local":
            path = recipe / source["name"]
            if not path.is_file():
                raise SourceError(f"the recipe lacks its file {source['name']}")
            check(path, sums)
            continue
        target = directory / source["name"]
        item = {"source": entry}
        if source["kind"] == "file":
            try:
                fetch_file(source, target)
            except SourceError:
                # A signature is not source code, and it was checked when Arch built the package.
                if source["name"].endswith((".sig", ".asc", ".sign")):
                    continue
                raise
            item["checkedWith"] = check(target, sums)
        elif source["kind"] == "git":
            target = target.with_name(f"{source['name']}.git.tar")
            item["commit"], item["checkedWith"] = fetch_git(source, target, scratch, sums)
            run("zstd", "--quiet", "-T1", "-10", "--rm", target)
            target = target.with_name(target.name + ".zst")
        else:
            raise SourceError(f"cannot fetch {entry}")
        with target.open("rb") as stream:
            item |= {"file": target.name, "bytes": target.stat().st_size,
                     "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
        record["files"].append(item)
    shutil.rmtree(scratch)
    return record


def pack(records: list[dict], output: Path, version: str) -> list[str]:
    """Put whole package directories into as few tar files as the size limit allows, in name order."""
    def owner(info):
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        return info

    parts, archive, used = [], None, 0
    for record in records:
        directory = output / "tree" / record["directory"]
        size = sum(path.lstat().st_size + 2048 for path in directory.rglob("*")) + 2048
        if size > PART_BYTES:
            raise SourceError(f"{record['directory']} alone is over the size limit")
        if archive is None or used + size > PART_BYTES:
            if archive:
                archive.close()
            parts.append(f"ferox-{version}-sources-{len(parts) + 1}.tar")
            archive, used = tarfile.open(output / parts[-1], "w"), 0
        archive.add(directory, arcname=f"ferox-{version}-sources/{record['directory']}", filter=owner)
        record["archive"], used = parts[-1], used + size
        shutil.rmtree(directory)
    if archive:
        archive.close()
    return parts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)

    bases: dict[str, list[dict]] = {}
    for package in json.loads(args.lock.read_text(encoding="utf-8"))["packages"]:
        bases.setdefault(package["base"], []).append(package)

    def attempt(item):
        started = time.monotonic()
        try:
            record = collect(*item, args.cache, args.output)
        except (SourceError, OSError, UnicodeError) as error:
            print(f"FAILED {item[0]}: {error}", flush=True)
            return None
        size = sum(entry["bytes"] for entry in record["files"])
        print(f"{record['directory']}: {len(record['files'])} files, {size / 2 ** 20:.1f} MiB, "
              f"{time.monotonic() - started:.0f} s{'; NOTE ' + record['note'] if 'note' in record else ''}", flush=True)
        return record

    with ThreadPoolExecutor(8) as pool:
        records = list(pool.map(attempt, sorted(bases.items())))
    if None in records:
        print(f"{records.count(None)} of {len(records)} package bases are incomplete", file=sys.stderr)
        return 1
    parts = pack(records, args.output, args.version)
    shutil.rmtree(args.output / "tree")
    shutil.rmtree(args.output / "scratch")
    (args.output / "SOURCES.json").write_text(json.dumps(
        {"schemaVersion": 1, "version": args.version, "archives": parts, "packageBases": records}, indent=2) + "\n",
        encoding="utf-8")
    print(f"{len(records)} package bases in {', '.join(parts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
