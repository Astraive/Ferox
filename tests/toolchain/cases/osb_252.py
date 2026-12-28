"""OSB-252: a difference between two roots is named by its first member, the field, and the step that made it."""
import evidence
from two_jobs import INPUTS, LIMIT, Job, compared, write

ticket = evidence.Ticket("OSB-252", "Root divergence witness", limits=(LIMIT,))


@ticket.reference("Pack the root in two jobs, and compare the inventories of the two packed roots.",
                  expected="Report equality at the root level as a separate observation.",
                  require={"root": {"equal": True, "sameIdentity": True, "first": None}, "imagesEqual": False, "rootLayer": []},
                  inputs=INPUTS)
def equal_roots(work):
    # The media get other labels, so that only the roots are equal.
    jobs = Job(work, "one"), Job(work, "two")
    jobs[0].build()
    jobs[1].build(volume="OTHER")
    report = compared(*jobs)
    root = report["root"]
    return {"root": {"equal": root["equal"], "sameIdentity": len(set(root["identities"])) == 1, "first": root["first"]},
            "imagesEqual": report["identicalBytes"], "rootLayer": report["layers"]["root-entry"], "identity": root["identities"][0]}


@ticket.contrasting("Change only the mode of one file that a hook of the build wrote. In another pair, change one of the profile.",
                    expected="Identify the member, field and creation stage.",
                    require={"hook": {"path": "usr/lib/cache", "change": "changed", "fields": ["mode"], "stage": "the fixture's hook"},
                             "profile": {"path": "etc/hostname", "change": "changed", "fields": ["mode"], "stage": "the profile"},
                             "verdicts": ["nondeterministic", "nondeterministic"], "members": [1, 1]}, inputs=INPUTS)
def one_mode(work):
    def pair(name, path):
        jobs = Job(work, f"{name}-one"), Job(work, f"{name}-two")
        for job, mode in zip(jobs, (0o644, 0o600)):
            def hook(root, mode=mode):
                write(root, "usr/lib/cache", b"a cache\n")
                (root / path).chmod(mode)
            job.build(change_root=hook)
        return compared(*jobs)
    hook, profile = pair("hook", "usr/lib/cache"), pair("profile", "etc/hostname")
    return {"hook": hook["root"]["first"], "profile": profile["root"]["first"], "verdicts": [hook["verdict"], profile["verdict"]],
            "members": [len(report["layers"]["root-entry"]) for report in (hook, profile)]}
