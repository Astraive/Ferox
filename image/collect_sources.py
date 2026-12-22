#!/usr/bin/env python3
"""Collect the source code of every package in an image, to publish beside the ISO.

    python3 image/collect_sources.py --lock packages.lock.json --cache PACKAGES --output DIR --version VERSION

The GPL and similar licenses ask whoever hands out binaries to hand out their source too; a link to Arch is
not enough. For each package this takes Arch's build recipe at the released version, proves with the binary
package's own record that it is the recipe the binary was built from, and downloads the sources the recipe
names, checked against the recipe's checksums. Nothing is built. No function of a recipe is run; the top level
of one is, by makepkg, where Arch kept no .SRCINFO, and only after that proof.

Needs curl, git, hg, makepkg, tar and zstd. Not for root: makepkg refuses that.

DIR receives SOURCES.json and ferox-VERSION-sources-N.tar, each under GitHub's 2 GiB limit.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
import argparse
import functools
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time

PACKAGING = "https://gitlab.archlinux.org/archlinux/packaging/packages"
# Arch's own copies of the sources it built from, for when a project's server does not answer.
ARCH_SOURCES = "https://sources.archlinux.org/sources/packages"
# Sources whose address in the recipe has stopped working, each with the reason.
REPLACEMENTS = json.loads((Path(__file__).resolve().parent / "source-replacements.json").read_text(encoding="utf-8"))
# GNU's main server turns busy clients away and asks them to use its mirrors: the first address picks one,
# the next two are on GNU's list of mirrors. The recipe's checksums decide whether a file is the right one.
GNU_MIRRORS = ("https://ftpmirror.gnu.org/", "https://mirrors.kernel.org/gnu/", "https://mirrors.ocf.berkeley.edu/gnu/")
PART_BYTES = 1900 * 1024 ** 2
# makepkg's names, strongest first.
DIGESTS = {"b2sums": "blake2b", "sha512sums": "sha512", "sha384sums": "sha384", "sha256sums": "sha256",
           "sha224sums": "sha224", "sha1sums": "sha1", "md5sums": "md5"}
# A recipe that downloads more while it builds would leave the collection incomplete.
FETCHES = re.compile(r"^[ \t]*(?:(?:cargo (?:fetch|vendor)|go (?:mod|get)|npm|yarn|pnpm|pip|meson subprojects download|"
                     r"git clone)\b|(?:curl|wget) +[-\"'$h]).*", re.MULTILINE)


class SourceError(Exception):
    pass


def run(*command, timeout=None):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
                                timeout=timeout, env=os.environ | {"GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        raise SourceError(f"{' '.join(map(str, command[:4]))} took over {timeout} s") from None
    if result.returncode:
        raise SourceError(f"{' '.join(map(str, command[:4]))} failed: {result.stderr.strip()[-400:]}")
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
        location, _, fragment = location.removeprefix(f"{kind[1]}+").partition("#")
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


def fetch_file(source: dict, target: Path, attempts: int = 3) -> str:
    """Download a file and return the address it came from."""
    if urlsplit(source["url"]).scheme not in ("https", "http", "ftp"):
        raise SourceError(f"unsupported address {source['url']}")
    part = target.with_name(target.name + ".part")
    urls = [source["url"]]
    if match := re.match(r"(?:https?|ftp)://(?:ftp\.gnu\.org/(?:pub/)?gnu/|gmplib\.org/download/(?=gmp/))", source["url"]):
        urls = [mirror + source["url"][match.end():] for mirror in GNU_MIRRORS] + urls
        attempts = 2
    turns = itertools.cycle(urls)

    def download():
        url = next(turns)
        run("curl", "--fail", "--silent", "--show-error", "--location", "--globoff", "--connect-timeout", "30",
            "--speed-limit", "1000", "--speed-time", "30", "--output", part, "--", url)
        return url

    used = retry(download, attempts * len(urls))
    part.rename(target)
    return used


def new_clone(clone: Path) -> None:
    shutil.rmtree(clone, ignore_errors=True)
    run("git", "init", "--quiet", "--bare", clone)
    # No housekeeping in the background, which would still write while the directory is removed.
    run("git", "-C", clone, "config", "gc.auto", "0")
    run("git", "-C", clone, "config", "maintenance.auto", "false")
    # As makepkg does: the whole tree as it was committed, without the changes a project asks git to make
    # to its own release archives. The checksums in the recipes are for exactly this.
    (clone / "info").mkdir(exist_ok=True)
    (clone / "info/attributes").write_text("* -export-subst -export-ignore\n")


def fetch_git(source: dict, target: Path, clone: Path, sums: dict[str, str], archived) -> tuple[str, str | None, str]:
    """Save the tree of one tag or commit as a tar file; return its commit, checksum name and origin."""
    kind, _, revision = source["fragment"].partition("=")
    if kind not in ("tag", "commit") or not revision:
        raise SourceError(f"{source['url']} is not pinned to a tag or commit")
    local = f"refs/tags/{revision}" if kind == "tag" else revision
    everything = ("+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")
    slow = ("-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30")

    def one_commit():
        run("git", *slow, "-C", clone, "fetch", "--quiet", "--depth=1", "--no-tags", "--", source["url"],
            f"{local}:{local}" if kind == "tag" else local, timeout=240)
        return source["url"]

    def from_arch():
        run("git", "-C", clone, "fetch", "--quiet", "--", archived(source["name"]).as_uri(), *everything)
        return ARCH_SOURCES

    def whole_history():
        # Not every server hands out a single commit.
        run("git", *slow, "-C", clone, "fetch", "--quiet", "--", source["url"], *everything, timeout=1200)
        return source["url"]

    problems = []
    for way in (one_commit, one_commit, from_arch, whole_history):
        try:
            new_clone(clone)
            origin = way()
            run("git", "-C", clone, "-c", "core.abbrev=no", "archive", "--format=tar", f"--output={target}", local)
            checked = check(target, sums)
            return run("git", "-C", clone, "rev-parse", f"{local}^{{commit}}").strip(), checked, origin
        except SourceError as error:
            problems.append(f"{way.__name__}: {error}")
            time.sleep(5)
    raise SourceError("; ".join(problems))


def fetch_hg(source: dict, target: Path, clone: Path, sums: dict[str, str]) -> tuple[str, str | None]:
    """Save the tree of one Mercurial tag or revision as a tar file; return its revision and checksum name."""
    kind, _, revision = source["fragment"].partition("=")
    if kind not in ("tag", "revision") or not re.fullmatch(r"\w[\w.-]*", revision):
        raise SourceError(f"{source['url']} is not pinned to a tag or revision")
    retry(lambda: (shutil.rmtree(clone, ignore_errors=True),
                   run("hg", "clone", "--quiet", "--noupdate", "--", source["url"], clone, timeout=1200)), 3)
    with target.open("wb") as stream:  # to standard output, as makepkg does: that decides the names inside
        subprocess.run(["hg", "--cwd", clone, "archive", "--rev", revision, "--type", "tar", "-"],
                       stdin=subprocess.DEVNULL, stdout=stream, check=True)
    return run("hg", "--cwd", clone, "log", "--rev", revision, "--template", "{node}"), check(target, sums)


def recipe_facts(recipe: Path, scratch: Path) -> dict[str, list[str]]:
    """Arch keeps a .SRCINFO beside each recipe. Recipes from before that need makepkg to write one."""
    path = recipe / ".SRCINFO"
    if path.is_file():
        return parse_srcinfo(path.read_text(encoding="utf-8"))
    return parse_srcinfo(run("env", "-i", "--chdir", recipe, "PATH=/usr/bin:/bin", f"HOME={scratch}", "makepkg",
                             "--printsrcinfo", timeout=60))


def unlisted_submodules(clone: Path, commit: str, address: str, names: set[str]) -> list[tuple[str, str, str]]:
    """Submodules of a project that the recipe has no source for: path, address and commit of each."""
    pins = {}
    for line in run("git", "-C", clone, "ls-tree", "-r", commit).splitlines():
        facts, _, path = line.partition("\t")
        if facts.startswith("160000 "):
            pins[path] = facts.split()[2]
    if not pins:
        return []
    settings: dict[str, dict[str, str]] = {}
    for line in run("git", "-C", clone, "config", "--blob", f"{commit}:.gitmodules", "--list").splitlines():
        key, _, value = line.partition("=")
        label, _, field = key.removeprefix("submodule.").rpartition(".")
        settings.setdefault(label, {})[field] = value
    found = []
    for path, pin in pins.items():
        label, entry = next(((label, entry) for label, entry in settings.items() if entry.get("path") == path), (path, {}))
        # The recipe may name its source after the submodule's address, its path or its label.
        words = {word.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") for word in (path, label, entry.get("url", ""))}
        if not words & names:
            if "url" not in entry:
                raise SourceError(f"nothing says where the submodule {path} comes from")
            url = entry["url"]
            found.append((path, urljoin(address.rstrip("/") + "/", url) if url.startswith(("./", "../")) else url, pin))
    return found


def pinned_by_parent(name: str, clones: dict[str, tuple[Path, str]]) -> str:
    """Find the commit of a source that the recipe leaves to the project that uses it as a submodule."""
    for clone, commit in clones.values():
        for line in run("git", "-C", clone, "ls-tree", "-r", commit).splitlines():
            mode, _, rest = line.partition(" ")
            if mode == "160000" and rest.partition("\t")[2].rsplit("/", 1)[-1] == name:
                return rest.split()[1]
        if name == "gnulib":
            listed = run("git", "-C", clone, "ls-tree", "--name-only", commit).splitlines()
            settings = run("git", "-C", clone, "show", f"{commit}:bootstrap.conf") if "bootstrap.conf" in listed else ""
            if match := re.search(r"^GNULIB_REVISION=([0-9a-f]{40})$", settings, re.MULTILINE):
                return match[1]
    raise SourceError(f"nothing says which commit of {name} is used")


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

    if match := FETCHES.search(pkgbuild.decode()):
        record["note"] = f"the recipe has a line that downloads: {match[0].strip()}"

    @functools.cache
    def arch_archive() -> Path:
        path, unpacked = scratch / "arch.src.tar.gz", scratch / "arch"
        fetch_file({"url": f"{ARCH_SOURCES}/{quote(f'{base}-{version}')}.src.tar.gz"}, path, attempts=2)
        with tarfile.open(path) as archive:
            archive.extractall(unpacked, filter="data")
        path.unlink()
        return unpacked / base

    def archived(source_name: str) -> Path:
        path = arch_archive() / source_name
        if not path.exists():
            raise SourceError(f"{source_name} is not in Arch's source archive")
        return path

    clones: dict[str, tuple[Path, str]] = {}
    entries = [(entry, sums, parse_source(entry)) for entry, sums in sources(recipe_facts(recipe, scratch))]
    names = {source["name"] for _, _, source in entries}
    # Pinned ones first: they say which commit of a submodule is meant.
    entries.sort(key=lambda item: item[2]["kind"] == "git" and not item[2]["fragment"])
    for entry, sums, source in entries:
        if source["kind"] == "local":
            path = recipe / source["name"]
            if not path.is_file():
                raise SourceError(f"the recipe lacks its file {source['name']}")
            check(path, sums)
            continue
        item = {"source": entry}
        if "inside" in source:
            item["submodule"] = source["inside"]
        if replacement := REPLACEMENTS.get(entry) or REPLACEMENTS.get(source["url"]):
            item["replaced"] = replacement
            if "source" in replacement:
                source, sums = parse_source(replacement["source"]), {}
            else:
                source["url"] = replacement["url"]
        target = directory / source["name"]
        if source["kind"] == "file":
            try:
                item["from"] = fetch_file(source, target)
            except SourceError as error:
                # A signature is not source code, and it was checked when Arch built the package.
                if source["name"].endswith((".sig", ".asc", ".sign")):
                    record["files"].append(item | {"missing": "a signature that its server no longer has"})
                    continue
                try:
                    shutil.copyfile(archived(source["name"]), target)
                except SourceError as second:
                    raise SourceError(f"{error}; {second}") from None
                item["from"] = ARCH_SOURCES
            item["checkedWith"] = check(target, sums)
        elif source["kind"] == "git":
            if not source["fragment"]:
                source["fragment"] = "commit=" + pinned_by_parent(source["name"], clones)
            target = target.with_name(f"{source['name']}.git.tar")
            clone = scratch / f"{source['name']}.git"
            item["commit"], item["checkedWith"], item["from"] = fetch_git(source, target, clone, sums, archived)
            clones[source["name"]] = clone, item["commit"]
            # The build may still use these, so they are collected too; the loop reaches them in turn.
            for path, address, pin in unlisted_submodules(clone, item["commit"], source["url"], names):
                entries.append((f"git+{address}#commit={pin}", {}, {
                    "kind": "git", "name": f"{source['name']}-{path.replace('/', '-')}", "url": address,
                    "fragment": f"commit={pin}", "inside": f"{source['name']}/{path}"}))
            run("zstd", "--quiet", "-T1", "-10", "--rm", target)
            target = target.with_name(target.name + ".zst")
        elif source["kind"] == "hg":
            target = target.with_name(f"{source['name']}.hg.tar")
            item["commit"], item["checkedWith"] = fetch_hg(source, target, scratch / source["name"], sums)
            item["from"] = source["url"]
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
        except (SourceError, OSError, UnicodeError, subprocess.SubprocessError, tarfile.TarError) as error:
            print(f"FAILED {item[0]}: {error}", flush=True)
            return None
        size = sum(entry.get("bytes", 0) for entry in record["files"])
        others = sum(entry.get("from") == ARCH_SOURCES for entry in record["files"])
        for entry in record["files"]:
            if odd := {key: entry[key] for key in ("missing", "submodule") if key in entry}:
                print(f"{record['directory']}: {entry['source']}: {odd}", flush=True)
        print(f"{record['directory']}: {len(record['files'])} files, {size / 2 ** 20:.1f} MiB, "
              f"{time.monotonic() - started:.0f} s{f'; {others} from Arch' if others else ''}{'; NOTE ' + record['note'] if 'note' in record else ''}", flush=True)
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
