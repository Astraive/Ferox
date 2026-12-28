"""OSB-253: a difference in the initial archive is not one in the kernel, and has the name of its member."""
import evidence
from two_jobs import INITRAMFS, INPUTS, KERNEL, LIMIT, Job, compared

ticket = evidence.Ticket("OSB-253", "Boot component difference report", limits=(LIMIT,))


def shown(report):
    return {name: {"part": row["part"], "equal": row["equal"], "members": row.get("members")} for name, row in report["components"].items()}


@ticket.reference("Take the kernel and the initial archive from two media, and index each by itself.",
                  expected="Compare kernel and initial archive identities independently.",
                  require={"components": {INITRAMFS: {"part": "initial archive", "equal": True, "members": []},
                                          KERNEL: {"part": "kernel", "equal": True, "members": None}},
                           "indexed": ["0/etc/modules", "0/init"]}, inputs=INPUTS)
def two_bundles(work):
    jobs = Job(work, "one"), Job(work, "two")
    for job in jobs:
        job.build()
    report = compared(*jobs)
    return {"components": shown(report), "indexed": sorted(jobs[0].contents["bundles"][INITRAMFS]),
            "digests": {name: row["digests"] for name, row in report["components"].items()}}


@ticket.contrasting("Change the content of one member of the initial archive.",
                    expected="Localize the difference without misclassifying the kernel.",
                    require={"components": {INITRAMFS: {"part": "initial archive", "equal": False,
                                                        "members": [{"path": "0/etc/modules", "fields": ["digest", "size"]}]},
                                            KERNEL: {"part": "kernel", "equal": True, "members": None}},
                             "firstLayer": "loader-asset", "rootEqual": True}, inputs=INPUTS)
def one_member(work):
    jobs = Job(work, "one"), Job(work, "two")
    jobs[0].build()
    jobs[1].build(members={"etc/modules": b"loop\nsquashfs\n"})
    report = compared(*jobs)
    return {"components": shown(report), "firstLayer": report["firstLayer"], "rootEqual": report["root"]["equal"]}
