"""OSB-128: read an archive back without the program that packed it."""
import evidence
from early_fixture import INPUTS, LIMIT, cpio, open_lab, zstd
from ferox_image.initramfs import compare, read_archive

ticket = evidence.Ticket(
    "OSB-128", "Archive read-back receipt",
    limits=(LIMIT, "A test helper packed this archive. The receipts OSB-128 in tests/image/observed read the one that "
            "mkinitcpio packed with bsdtar."))


@ticket.reference("Read the finished archive and compare it with the entries it was made of.",
                  expected="Match file types, content digests, links and execution bits.",
                  require={"differences": [], "kinds": {"directory": 38, "file": 63, "link": 26}, "executable": 23}, inputs=INPUTS)
def complete_archive(work):
    members = open_lab(work).members()
    (_, found), = read_archive(zstd(cpio(members.values()))).segments
    kinds = {}
    for member in found:
        kinds[member.kind] = kinds.get(member.kind, 0) + 1
    return {"differences": list(map(str, compare(members.values(), found))), "kinds": dict(sorted(kinds.items())),
            "executable": sum(member.kind == "file" and bool(member.mode & 0o111) for member in found),
            "entries": {member.name: member.describe() for member in found}}


@ticket.contrasting("Cut a copy in the middle of its last entry.",
                    expected="Reject the incomplete archive rather than counting readable entries.",
                    require={"codes": ["incomplete-archive"], "readable": 126}, inputs=INPUTS)
def truncated_copy(work):
    data = cpio(open_lab(work).members().values())
    last = data.rindex(b"070701", 0, data.rindex(b"070701"))
    refused = evidence.refusals(lambda: read_archive(zstd(data[:last + 60])))
    return {"codes": [item["code"] for item in refused], "readable": int(refused[0]["path"].strip("/")), "refused": refused}


@ticket.contrasting("Leave out only the end mark.",
                    expected="Reject the incomplete archive rather than counting readable entries.",
                    require={"codes": ["incomplete-archive"]}, inputs=INPUTS)
def no_end_mark(work):
    data = cpio(open_lab(work).members().values())
    refused = evidence.refusals(lambda: read_archive(data[:data.rindex(b"070701")]))
    return {"codes": [item["code"] for item in refused], "refused": refused}
