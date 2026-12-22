"""OSB-111: nothing may be used before the stage that makes it available."""
import evidence
from early_fixture import INPUTS, LIMIT, TARGET, UEFI, open_lab
from ferox_image import early_boot

ticket = evidence.Ticket("OSB-111", "First-use dependency report", limits=(LIMIT,))


def order(lab, report):
    """For each need: the stage that opens its place, and the stage that uses it first. Before every stage is -1."""
    opened = early_boot.opened(lab.policy)
    return {option: [opened[item["place"]], number] for number, row in enumerate(report["stages"])
            for option, item in row["needs"].items()}


@ticket.reference("Order everything the live targets need along the start sequence.",
                  expected="Every prerequisite precedes first use.", require={"late": {TARGET: [], UEFI: []}}, inputs=INPUTS)
def start_sequence(work):
    lab = open_lab(work)
    orders = {target: order(lab, early_boot.sequence(lab.policy, lab.review, target, lab.places()))
              for target in early_boot.live_targets(lab.policy)}
    return {"late": {target: [option for option, (opened, used) in rows.items() if opened >= used]
                     for target, rows in orders.items()}, "openedAndUsed": orders}


@ticket.contrasting("Leave the module that opens the packed root only inside that root.",
                    expected="Show the concrete unsatisfied cycle.",
                    require={"refused": [{"code": "unsatisfied-cycle", "path": "/stages/root", "subject": "CONFIG_SQUASHFS",
                                          "related": ["root", "kernel/fs/squashfs/squashfs.ko.zst", "root", "root", "root"]}]},
                    inputs=INPUTS)
def reader_inside_what_it_opens(work):
    lab = open_lab(work)
    places = lab.places(item.path for item in lab.early.modules if item.name != "squashfs")
    return {"refused": evidence.refusals(lambda: early_boot.sequence(lab.policy, lab.review, TARGET, places))}


@ticket.contrasting("Compress the initramfs with a decoder that is itself a module in it.",
                    expected="Show the concrete unsatisfied cycle.",
                    require={"stage": "/stages/archive", "code": "missing-capability"}, inputs=INPUTS)
def decoder_inside_the_archive(work):
    lab = open_lab(work)
    refused = evidence.refusals(lambda: early_boot.sequence(
        lab.policy, lab.review, TARGET, lab.places(options=lab.options | {"CONFIG_RD_ZSTD": "m"})))
    return {"stage": refused[0]["path"], "code": refused[0]["code"], "refused": refused}
