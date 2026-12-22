"""OSB-109: changes go to memory, or the start stops."""
import evidence
from early_fixture import INPUTS, LIMIT, TARGET, open_lab
from ferox_image import early_boot

ticket = evidence.Ticket("OSB-109", "Volatile backend check", limits=(LIMIT,))
COMMAND = "archisobasedir=ferox archisosearchuuid=2026-12-15-00-00-00-00 console=tty0 console=ttyS0,115200"


@ticket.reference("Resolve the memory file system and the writable layer in the reviewed configuration.",
                  expected="All required facilities are present before writes begin.",
                  require={"parts": {"CONFIG_TMPFS": {"role": "backing", "place": "kernel", "provider": "built in"},
                                     "CONFIG_OVERLAY_FS": {"role": "layer", "place": "initramfs",
                                                           "provider": "kernel/fs/overlayfs/overlay.ko.zst"}},
                           "persistentStore": None}, inputs=INPUTS)
def memory_layer(work):
    lab = open_lab(work)
    return early_boot.volatile_backend(lab.policy, lab.review, TARGET, lab.places(), [COMMAND])


@ticket.contrasting("Build the kernel without tmpfs.", expected="Stop before choosing any persistent fallback.",
                    require={"backend": None, "refused": [{"code": "missing-temporary-storage", "path": "/volatile/backing",
                                                           "subject": "CONFIG_TMPFS", "related": [TARGET]}]}, inputs=INPUTS)
def no_tmpfs(work):
    lab = open_lab(work)
    chosen = []
    places = lab.places(options=lab.options | {"CONFIG_TMPFS": "n"})
    refused = evidence.refusals(lambda: chosen.append(
        early_boot.volatile_backend(lab.policy, lab.review, TARGET, places, [COMMAND])))
    return {"backend": chosen[0] if chosen else None, "refused": refused}


@ticket.contrasting("Let a boot entry name a disk for the changes.", expected="The entry is refused.",
                    require={"refused": [{"code": "persistent-store", "path": "/volatile/persistent",
                                          "subject": "cow_label=STORE", "related": []}]}, inputs=INPUTS)
def persistent_entry(work):
    lab = open_lab(work)
    return {"refused": evidence.refusals(lambda: early_boot.volatile_backend(
        lab.policy, lab.review, TARGET, lab.places(), [f"{COMMAND} cow_label=STORE"]))}
