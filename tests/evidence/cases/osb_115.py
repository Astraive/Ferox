"""OSB-115: compressed modules and what can unpack them early."""
import evidence
from early_fixture import INPUTS, LIMIT, module, open_lab, zstd
from ferox_image import modules
from ferox_image.documents import sha256

ticket = evidence.Ticket(
    "OSB-115", "Module encoding map",
    limits=(LIMIT, "The loader is taken to read only what the kernel unpacks itself. kmod may read more with its libraries."))


@ticket.reference("Compare the zstd modules with the reviewed configuration.",
                  expected="Preserve the stored and unpacked identities separately.",
                  require={"readable": ["none", "zstd"], "encodings": ["zstd"], "storedIsUnpacked": False,
                           "unpackedMatches": True}, inputs=INPUTS)
def zstd_modules(work):
    lab = open_lab(work)
    readable = modules.decoders(lab.options)
    rows = modules.encodings(lab.early, readable)
    cdrom = module({"name": ["cdrom"], "vermagic": [lab.build.vermagic]})
    return {"readable": readable, "encodings": sorted({row["encoding"] for row in rows.values()}),
            "storedIsUnpacked": any(row["stored"] == row["unpacked"] for row in rows.values()),
            "unpackedMatches": rows["cdrom"]["unpacked"] == sha256(cdrom) and rows["cdrom"]["stored"] == sha256(zstd(cdrom)),
            "modules": rows}


@ticket.contrasting("Build the kernel without its module decompressor.",
                    expected="Report the unreadable module before assembly.",
                    require={"readable": ["none"], "refused": [
                        {"code": "unreadable-module", "path": "/kernel~1drivers~1cdrom~1cdrom.ko.zst", "subject": "cdrom",
                         "related": []}]}, inputs=INPUTS)
def no_decoder(work):
    lab = open_lab(work)
    readable = modules.decoders(lab.options | {"CONFIG_MODULE_DECOMPRESS": "n"})
    return {"readable": readable, "refused": evidence.refusals(
        lambda: modules.encodings(modules.closure(lab.tree, ["cdrom"]), readable))}
