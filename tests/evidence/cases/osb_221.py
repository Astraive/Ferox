"""OSB-221: every reader of the medium finds each file under one name of its own."""
import evidence
from ferox_image.medium import check_names
from medium_fixture import INPUTS, LIMIT, with_lab

ticket = evidence.Ticket(
    "OSB-221", "Volume name compatibility report", limits=
    (LIMIT,
     "The rules for each view are those of ISO 9660 level 3, Joliet, Rock Ridge and FAT. After writing, a build reads the three trees "
     "of the ISO itself and compares every name and place."))
VIEWS = ("iso9660", "joliet", "rockRidge")


@ticket.reference("Spell every name of the medium as each of its readers has it, and those of the partition as FAT has them.",
                  expected="Each reader resolves the intended unique path.",
                  require={"kernel": {"iso9660": "/FEROX/BOOT/X86_64/VMLINUZ_LINUX", "joliet": "/ferox/boot/x86_64/vmlinuz-linux",
                                      "rockRidge": "/ferox/boot/x86_64/vmlinuz-linux", "fat": "/ferox/boot/x86_64/vmlinuz-linux"},
                           "distinct": True}, inputs=INPUTS)
def every_reader(work):
    def look(lab):
        views = check_names(lab.tree, VIEWS) | check_names(lab.partition, ("fat",))
        return {"kernel": {view: names["/ferox/boot/x86_64/vmlinuz-linux"] for view, names in views.items()},
                "distinct": all(len(set(names.values())) == len(names) for names in views.values()), "views": views}
    return with_lab(work, look)


@ticket.contrasting(
    "Add a second kernel that differs from the first only in one sign, and one that differs only in case.",
    expected="Reject the ambiguity before producing boot entries.", require={
        "refused": [["name-collision", "iso9660", ["/ferox/boot/x86_64/vmlinuz-linux", "/ferox/boot/x86_64/vmlinuz_linux"]]],
        "partition": [["name-collision", "fat", ["/ferox/boot/x86_64/Vmlinuz-linux", "/ferox/boot/x86_64/vmlinuz-linux"]]]
    }, inputs=INPUTS)
def one_name_for_two(work):
    def look(lab):
        add = {
            "tree": [*lab.tree, "/ferox/boot/x86_64/vmlinuz_linux"],
            "partition": [*lab.partition, "/ferox/boot/x86_64/Vmlinuz-linux"]
        }
        return {
            "refused": [[item["code"], item["subject"], list(item["related"])]
                        for item in evidence.refusals(lambda: check_names(add["tree"], VIEWS))],
            "partition": [[item["code"], item["subject"], list(item["related"])]
                          for item in evidence.refusals(lambda: check_names(add["partition"], ("fat",)))]
        }
    return with_lab(work, look)
