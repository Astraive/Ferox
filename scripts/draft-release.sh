#!/usr/bin/env bash
# Make an unpublished draft release from a finished build. Run by the image workflow.
#
#   GH_TOKEN=... GITHUB_REPOSITORY=owner/name scripts/draft-release.sh VERSION IMAGE_DIR SOURCES_DIR RESULTS_DIR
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
# From the virtual machine tests on both firmwares, the look at the live root, and the early boot and live root cases.
mapfile -t receipts < <(find "$results" -name '*receipt.json' | sort)
((${#receipts[@]} == 212)) || die "expected 212 test receipts, found ${#receipts[@]}"
[[ "$(jq --raw-output .source.revision "$image/build-receipt.json")" == "$revision" ]] || die "the image is from another commit"
python3 -I -B scripts/image-contents.py verify "$image" || die "the image is not the one of its receipt"
python3 -I -B scripts/check-evidence.py "$image" "${receipts[@]}" || die "a receipt is not about this ISO and revision"
for receipt in "${receipts[@]}"; do
    jq --exit-status '.observation.verdict == "Pass"' "$receipt" >/dev/null || die "$receipt is not a Pass"
done

# Beside the image, because hard links cannot cross filesystems.
files="$(mktemp -d -p "$(dirname -- "$image")")"
trap 'rm -rf -- "$files"' EXIT
ln -- "$image/$iso" "$image/packages.lock.json" "$image/licenses.txt" "$image/contents.json.gz" \
    "$image/build-receipt.json" "$sources/SOURCES.json" "$sources"/*.tar "$files/"
tar --create --gzip --file "$files/test-receipts.tar.gz" --directory "$results" --owner=0 --group=0 \
    "${receipts[@]#"$results/"}"
(cd -- "$files" && sha256sum -- * >"$results/SHA256SUMS")
mv -- "$results/SHA256SUMS" "$files/"
while read -r size name; do
    ((size < 2 * 1024 ** 3)) || die "$name is over GitHub's limit of 2 GiB"
done < <(stat --format '%s %n' "$files"/*)

# Nothing here may be guessed: a failed look-up stops the script. Drafts have no tag yet, so they go by id.
releases() { gh api --paginate "repos/$GITHUB_REPOSITORY/releases?per_page=100" --jq ".[] | select(.tag_name == \"$tag\") | $1"; }
found="$(releases '"\(.id) \(.draft)"')"
[[ "$found" != *false* ]] || die "$tag is already published"

# The older draft stays until the new one is complete.
gh release create "$tag" --draft --prerelease --target "$revision" --title "INCOMPLETE Ferox $version" \
    --notes "Draft. The notes are written and approved before this is published." "$files"/*
for wait in 0 5 15 30; do  # the list can lag behind
    sleep "$wait"
    new="$(comm -13 <(cut -d' ' -f1 <<<"$found" | sort) <(releases .id | sort))"
    [[ -z "$new" ]] || break
done
[[ "$new" =~ ^[0-9]+$ ]] || die "cannot tell which draft is the new one: $new"
wanted="$(cd -- "$files" && stat --format '%s %n' -- * | sort)"
uploaded="$(gh api "repos/$GITHUB_REPOSITORY/releases/$new" --jq '.assets[] | select(.state == "uploaded") | "\(.size) \(.name)"' | sort)"
[[ "$uploaded" == "$wanted" ]] || die "the draft is incomplete; it has: $uploaded"
# The tag is sent again because GitHub drops it from a draft that is changed without it.
changed="$(gh api --method PATCH "repos/$GITHUB_REPOSITORY/releases/$new" -f name="Ferox $version" -f tag_name="$tag" \
    --jq '"\(.draft) \(.tag_name)"')"
[[ "$changed" == "true $tag" ]] || die "the new draft $new is wrong after its renaming: $changed"

while read -r id _; do
    [[ -n "$id" ]] || continue
    # Look again: someone may have published it in the meantime.
    draft="$(gh api "repos/$GITHUB_REPOSITORY/releases/$id" --jq .draft)"
    [[ "$draft" == true ]] || die "release $id is no longer a draft"
    gh api --method DELETE "repos/$GITHUB_REPOSITORY/releases/$id" --silent
done <<<"$found"
printf 'draft %s of %s:\n%s\n' "$new" "$tag" "$uploaded"
