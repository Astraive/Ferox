#!/usr/bin/env python3
"""Check the kernel records in image/kernel, or make the observed ones again. See docs/architecture/kernel-baseline.md.

  check                            compare the records with each other and with the input lock
  reasons                          print every configuration difference with its reason
  stage --source DIR --work DIR    apply the series to a copy of the reviewed source; --output DIR also lets that
                                   source's Kconfig settle the options, and --override OPTION=VALUE tries a change
  observe --inputs DIR --output D  make the observed records from downloaded inputs; the workflow
                                   check-kernel-records.yml prepares DIR
"""
from collections import Counter
from pathlib import Path
import argparse
import json
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import kernel, kernel_patches  # noqa: E402
from ferox_image.documents import Refusal, refuse, sha256  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

RECORDS = ROOT / "image/kernel"
PACKAGE = "image:core/linux"
RECIPE = "https://gitlab.archlinux.org/archlinux/packaging/packages/linux.git"
STABLE = "https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git"
ARCH = "https://github.com/archlinux/linux"
ZSTD = b"\x28\xb5\x2f\xfd"


def load() -> tuple:
    return (kernel.decode_baseline((RECORDS / "baseline.json").read_bytes()),
            kernel.decode_review((RECORDS / "review.json").read_bytes()),
            kernel_patches.decode_series((RECORDS / "patch-series.json").read_bytes()),
            kernel.read_differences((RECORDS / "config-differences.txt").read_bytes()))


def check() -> None:
    baseline, review, series, differences = load()
    lock = decode((ROOT / "image/inputs.lock.json").read_bytes())
    configuration = (RECORDS / "config.x86_64").read_bytes()
    kernel.locked_kernel(baseline, lock)
    options = kernel.bound_configuration(baseline, configuration)
    for row in differences.rows:
        if options.get(row.option, "n") != row.effective:
            raise refuse("stale-differences", "/", "is not what the configuration has", subject=row.option)
    reasons = Counter(reason.kind for reason in kernel.explain(differences, review))
    if review.overrides:
        raise refuse("override-without-build", "/overrides", "the distribution's kernel has no local options")
    targets = [kernel.trace(review, options, target.id) for target in review.targets]
    decision = kernel_patches.stock_fallback(baseline, lock, configuration, series, review.evidence)
    sheet = kernel.distribution_worksheet(baseline, review)
    dispositions = Counter(item["disposition"] for item in sheet["items"])
    print(f"kernel         {baseline.build.release}, {baseline.package.digest}\n"
          f"identity       {baseline.identity}\n"
          f"source         {', '.join(source.revision for source in baseline.sources)}\n"
          f"configuration  {baseline.configuration.digest}\n"
          f"differences    {reasons['consumer']} with a consumer, {reasons['exclusion']} excluded\n"
          f"targets        {', '.join(target['target'] for target in targets)}\n"
          f"decision       {decision['decision']}, {decision['conditions']['emptySeries']}\n"
          f"distribution   {', '.join(f'{count} {name}' for name, count in dispositions.items())}; "
          f"{len(sheet['obligations'])} missing answers")


def reasons() -> None:
    _, review, _, differences = load()
    for row in kernel.explain(differences, review):
        print(row.option, row.default, row.effective, row.kind, "; ".join(row.names), sep="\t")


def stage(source: Path, work: Path, output: Path | None, trials: list[str]) -> None:
    baseline, review, series, _ = load()
    configuration = (RECORDS / "config.x86_64").read_bytes()
    options = kernel.bound_configuration(baseline, configuration)
    overrides = (*review.overrides, *(kernel.Override(option, value, "trial", None)
                                      for option, _, value in (trial.partition("=") for trial in trials)))
    replay = kernel_patches.apply_series(series, RECORDS, source, work, options, overrides)
    kernel_patches.check_staged(replay, work)
    print(json.dumps(replay.journal(), indent=2))
    if output:
        report = kernel_patches.resolve_configuration(series, configuration, overrides, work, output)
        kernel_patches.check_staged(replay, work)  # Kconfig wrote only to the output
        print(json.dumps(report, indent=2))


def run(*command, **options) -> str:
    return run_bytes(*command, **options).decode().strip()


def run_bytes(*command, **options) -> bytes:
    return subprocess.run(list(map(str, command)), check=True, stdout=subprocess.PIPE, **options).stdout


def same(what: str, *values) -> None:
    if len(set(values)) != 1:
        raise refuse("observation-mismatch", "/", f"{what}: {', '.join(map(str, values))}")


def signer(signature: Path, keys: Path, data: bytes) -> str:
    """Check a detached signature with the keys in the recipe; return the primary key of the signer."""
    home = signature.parent / "gnupg"
    home.mkdir(mode=0o700, exist_ok=True)
    gpg = ("gpg", "--homedir", home, "--batch", "--quiet")
    run(*gpg, "--import", *sorted(keys.glob("*.asc")), stderr=subprocess.DEVNULL)
    status = run(*gpg, "--status-fd", "1", "--verify", signature, "-", input=data, stderr=subprocess.DEVNULL)
    if not re.search(r"^\[GNUPG:\] GOODSIG ", status, re.MULTILINE):
        raise refuse("bad-signature", "/", signature.name)
    return re.search(r"^\[GNUPG:\] VALIDSIG .* ([0-9A-F]{40})$", status, re.MULTILINE)[1]


def git_tree(directory: Path) -> str:
    """The id git gives this directory's content, to compare with the tree of a commit."""
    repository = directory.parent / f"{directory.name}.git"
    run("git", "init", "--quiet", "--bare", repository)
    git = ("git", "--git-dir", repository, "--work-tree", directory, "-c", "core.autocrlf=false")
    run(*git, "add", "--all", "--force", ".")
    return run(*git, "write-tree")


def commit_tree(url: str, revision: str, clone: Path) -> tuple[str, str]:
    """Fetch one tag, without its files where the server allows that; return its commit and tree."""
    run("git", "init", "--quiet", "--bare", clone)
    run("git", "-C", clone, "fetch", "--quiet", "--depth=1", "--filter=tree:0", url, f"refs/tags/{revision}")
    commit = run("git", "-C", clone, "rev-parse", "FETCH_HEAD^{commit}")
    text = run("git", "-C", clone, "cat-file", "commit", commit)
    return commit, re.match(r"tree ([0-9a-f]{40})", text)[1]


def boot_image(path: Path) -> tuple[str, bytes]:
    """Read the version text and the uncompressed kernel from an x86 bzImage with a zstd payload."""
    image = path.read_bytes()
    start = struct.unpack_from("<H", image, 0x20E)[0] + 0x200
    payload = image.index(ZSTD, 0x200 * (image[0x1F1] + 1))
    # The image goes on after the compressed part, which zstd reports as an error.
    content = subprocess.run(["zstd", "-dcq"], input=image[payload:], capture_output=True, check=False).stdout
    return image[start:image.index(b"\0", start)].decode(), content


def observe(inputs: Path, output: Path) -> None:
    lock = decode((ROOT / "image/inputs.lock.json").read_bytes())
    package = next(package for package in lock.packages if package.key == PACKAGE)
    version, label = re.fullmatch(r"([0-9.]+)\.(arch[0-9]+)-[0-9]+", package.version).groups()
    main, headers, recipe, source = (inputs / name for name in ("linux", "linux-headers", "recipe", "source"))

    same("package", package.digest, sha256((inputs / package.filename).read_bytes()))
    release, = (path.name for path in (main / "usr/lib/modules").iterdir())
    tree = main / "usr/lib/modules" / release
    text, content = boot_image(tree / "vmlinuz")
    same("release in the boot image", release, text.split()[0])
    compiler = re.search(rb"Linux version \S+ \([^)]*\) \((.+)\) #", content)[1].decode()

    # The package says which recipe built it, and the recipe says which sources.
    recipe_text = (recipe / "PKGBUILD").read_text(encoding="utf-8")
    recipe_digest = sha256((recipe / "PKGBUILD").read_bytes())
    for name in (main, headers):
        info = (name / ".BUILDINFO").read_text(encoding="utf-8")
        same("recipe", recipe_digest, "sha256:" + re.search(r"^pkgbuild_sha256sum = (.+)$", info, re.MULTILINE)[1])
    configuration = kernel.embedded_configuration(content)
    build = headers / "usr/lib/modules" / release / "build"
    same("configuration", *map(sha256, (configuration, (build / ".config").read_bytes(),
                                        (recipe / "config.x86_64").read_bytes())))

    keys = re.search(r"^validpgpkeys=\((.*?)^\)", recipe_text, re.MULTILINE | re.DOTALL)[1]
    work = source / f"linux-{version}"
    sources = []
    for role, name, signature, repository, tag, address in (
            ("upstream-release", f"linux-{version}.tar.xz", f"linux-{version}.tar.sign", STABLE, f"v{version}",
             f"https://cdn.kernel.org/pub/linux/kernel/v{version.split('.')[0]}.x/"),
            ("arch-patch", f"linux-v{version}-{label}.patch.zst", f"linux-v{version}-{label}.patch.zst.sig", ARCH,
             f"v{version}-{label}", f"{ARCH}/releases/download/v{version}-{label}/")):
        data = (source / name).read_bytes()
        digest = sha256(data)
        if digest.removeprefix("sha256:") not in recipe_text:
            raise refuse("observation-mismatch", "/", f"the recipe does not name {name} with {digest}")
        # Kernel.org signs the uncompressed archive.
        signed = run_bytes("xz", "-dc", source / name) if role == "upstream-release" else data
        key = signer(source / signature, recipe / "keys/pgp", signed)
        if key not in keys:
            raise refuse("bad-signature", "/", f"the recipe does not accept {key}")
        if role == "upstream-release":
            run("tar", "-xf", source / name, "-C", source)
        else:
            subprocess.run(["patch", "-d", work, "-Np1", "--quiet"], check=True,
                           input=run_bytes("zstd", "-dcq", source / name))
        commit, expected = commit_tree(repository, tag, source / f"{role}.git")
        same(f"tree of {role}", expected, git_tree(work))
        (source / f"linux-{version}.git").rename(source / f"{role}-tree.git")
        sources.append({"role": role, "locator": address + name, "digest": digest, "repository": repository,
                        "revision": f"git-sha1:{commit}", "key": key})

    vermagic = {line for line in (inputs / "vermagic.txt").read_text().splitlines() if line.strip()}
    same("vermagic", *vermagic)
    modules = {re.sub(r"\.o$", ".ko", name) for name in (tree / "modules.order").read_text().split()}
    files = {path.relative_to(tree).as_posix().removesuffix(".zst") for path in tree.rglob("*.ko.zst")}
    same("module files", len(files), len(modules), len(files & modules))
    review = kernel.decode_review((RECORDS / "review.json").read_bytes())
    for facility in review.facilities:
        for option, name in facility.modules.items():
            if not (tree / name).is_file():
                raise refuse("missing-module", f"/facilities/{facility.id}", name, subject=option)

    license_text = next(item.identity for item in review.distribution if item.id == "license-text")
    same("license text", license_text, sha256((work / "COPYING").read_bytes()))

    baseline = {
        "kind": kernel.BASELINE, "schemaVersion": 1,
        "package": {"key": package.key, "version": package.version, "filename": package.filename,
                    "digest": package.digest},
        "build": {"release": release, "version": text, "compiler": compiler,
                  "kernel": sha256((tree / "vmlinuz").read_bytes()),
                  "vermagic": vermagic.pop().strip(), "modules": len(modules),
                  "moduleOrder": sha256((tree / "modules.order").read_bytes()),
                  "builtinModules": sha256((tree / "modules.builtin").read_bytes())},
        "recipe": {"locator": RECIPE, "revision": f"git-sha1:{run('git', '-C', recipe, 'rev-parse', 'HEAD')}",
                   "digest": recipe_digest},
        "sources": sources,
        "tree": kernel_patches.tree_digest(work),
        "configuration": {"digest": sha256(configuration), "origin": [
            "carried in the boot image of the locked package (CONFIG_IKCONFIG)",
            f"build/.config in linux-headers {sha256((inputs / 'linux-headers.pkg.tar.zst').read_bytes())}",
            "config.x86_64 at the recipe revision"]},
        "review": {"method": "Package signatures checked by pacman; recipe matched by the package's own build record; "
                             "sources matched by the recipe's checksums, their signatures and the trees of the named "
                             "commits.",
                   "procedure": ".github/workflows/check-kernel-records.yml"},
    }
    definitions = option_definitions(work)
    default = (inputs / "default.config").read_bytes()
    output.mkdir(parents=True, exist_ok=True)
    (output / "baseline.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    (output / "config.x86_64").write_bytes(configuration)
    (output / "config-differences.txt").write_bytes(
        kernel.write_differences(kernel.make_differences(default, configuration, definitions)))


def option_definitions(source: Path) -> dict[str, str]:
    """Find the Kconfig file that defines each option, for x86."""
    found: dict[str, str] = {}
    for path in sorted(source.rglob("Kconfig*")):
        name = path.relative_to(source).as_posix()
        if path.is_file() and (not name.startswith("arch/") or name.startswith("arch/x86/") or name == "arch/Kconfig") \
                and not name.startswith(("scripts/kconfig/", "Documentation/")):
            for option in re.findall(r"^\s*(?:menu)?config\s+(\w+)", path.read_text(encoding="utf-8"), re.MULTILINE):
                found.setdefault(f"CONFIG_{option}", name)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("reasons")
    apply = commands.add_parser("stage")
    apply.add_argument("--source", type=Path, required=True)
    apply.add_argument("--work", type=Path, required=True)
    apply.add_argument("--output", type=Path)
    apply.add_argument("--override", action="append", default=[], metavar="OPTION=VALUE")
    make = commands.add_parser("observe")
    make.add_argument("--inputs", type=Path, required=True)
    make.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        {"check": check, "reasons": reasons, "observe": lambda: observe(args.inputs, args.output),
         "stage": lambda: stage(args.source, args.work, args.output, args.override)}[args.command]()
    except Refusal as refusal:
        for diagnostic in refusal.diagnostics:
            print(f"ERROR: {diagnostic}", file=sys.stderr)
        return 1
    except (OSError, LookupError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
