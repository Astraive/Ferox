#!/usr/bin/env bash
# Make an unpublished draft release from a finished build. Run by the image workflow.
#
#   GH_TOKEN=... scripts/draft-release.sh VERSION IMAGE_DIR SOURCES_DIR RESULTS_DIR
#
# It never publishes: a person reads the draft and its notes first. An older draft of the same
# version is replaced; a published release is never touched.
set -euo pipefail

version="${1:?version}" image="${2:?image directory}" sources="${3:?sources directory}" results="${4:?results directory}"
tag="v$version"
iso="ferox-$version-x86_64.iso"
revision="$(git rev-parse HEAD)"

die() { printf 'draft-release: %s\n' "$*" >&2; exit 1; }

(cd -- "$image" && sha256sum --check --quiet SHA256SUMS) || die "the image files changed after the build"
# Four virtual machine tests, of which the two installations also restore a snapshot.
mapfile -t receipts < <(find "$results" -name '*receipt.json' | sort)
((${#receipts[@]} == 6)) || die "expected 6 test receipts, found ${#receipts[@]}"
digest="$(sha256sum -- "$image/$iso" | cut -d' ' -f1)"
for receipt in "${receipts[@]}"; do
    jq --exit-status --arg digest "$digest" \
        '.observation.verdict == "Pass" and .subject.kind == "image" and .subject.sha256 == $digest' \
        "$receipt" >/dev/null || die "$receipt is not a Pass for this ISO"
done

files="$(mktemp -d)"
trap 'rm -rf -- "$files"' EXIT
ln -- "$image/$iso" "$image/packages.lock.json" "$image/licenses.txt" "$image/build-receipt.json" \
    "$sources/SOURCES.json" "$sources"/*.tar "$files/"
tar --create --gzip --file "$files/test-receipts.tar.gz" --directory "$results" --owner=0 --group=0 \
    "${receipts[@]#"$results/"}"
(cd -- "$files" && sha256sum -- * >"$results/SHA256SUMS")
mv -- "$results/SHA256SUMS" "$files/"
while read -r size name; do
    ((size < 2 * 1024 ** 3)) || die "$name is over GitHub's limit of 2 GiB"
done < <(stat --format '%s %n' "$files"/*)

state="$(gh release view "$tag" --json isDraft --jq .isDraft 2>/dev/null || true)"
case "$state" in
    '') ;;
    true) gh release delete "$tag" --yes ;;
    *) die "$tag is already published" ;;
esac
gh release create "$tag" --draft --prerelease --target "$revision" --title "Ferox $version" \
    --notes "Draft. The notes are written and approved before this is published." "$files"/*
gh release view "$tag" --json isDraft,assets --jq '"draft: \(.isDraft)", (.assets[] | "\(.size) \(.name)")'
