"""BLD-008: what differs between two builders' directories does not reach the image; what matters stays visible."""
import os

import evidence
from ferox_image import inventory, staging
from small_medium import EPOCH, FIXTURE, SESSION, checkout, owners

ticket = evidence.Ticket(
    "BLD-008", "Normalized fixture inventories",
    limits=("Three small files stand for the profile. Files of packages are never normalized; OSB-206 compares them with "
            "what their package declares.",))


def build(work, name, **who):
    staging.place(checkout(work, f"checkout-{name}", **who), work / name, owners(work).numbers("root:root"), EPOCH)
    return work / name


@ticket.reference("Place one profile from two checkouts that were made in opposite order, at other times.",
                  expected="The same normalized fixture inventory.",
                  require={"checkoutsDiffer": True, "identical": True, "times": [EPOCH]}, inputs=(FIXTURE, SESSION))
def two_directories(work):
    trees = [build(work, "one"), build(work, "two", owner=2000, mask=0o077, when=EPOCH + 90_000, backwards=True)]
    before = [inventory.take(work / f"checkout-{name}") for name in ("one", "two")]
    rows = [inventory.take(tree) for tree in trees]
    return {"checkoutsDiffer": bool(inventory.differences(*before)), "identical": inventory.encode(rows[0]) == inventory.encode(rows[1]),
            "times": sorted({row["time"] for row in rows[0].values()}), "inventory": rows[0], "identity": inventory.identity(rows[0])}


@ticket.contrasting("Change the content of one file, the owner of a second and the mode of a third.",
                    expected="Meaningful changes are still detected.",
                    require={"differences": [["etc/hostname", "content", ["digest"]], ["usr/bin", "metadata", ["mode"]],
                                             ["usr/bin/tool", "metadata", ["group", "owner"]]]}, inputs=(FIXTURE, SESSION))
def real_changes(work):
    before = inventory.normalized(inventory.take(build(work, "one")), EPOCH)
    tree = build(work, "two")
    (tree / "etc/hostname").write_text("other\n")
    os.chown(tree / "usr/bin/tool", 1000, 1000)
    (tree / "usr/bin").chmod(0o700)
    after = inventory.normalized(inventory.take(tree), EPOCH)
    return {"differences": [[row["path"], row["kind"], sorted(row["fields"])] for row in inventory.differences(before, after)]}
