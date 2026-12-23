"""VER-004: the zero-profile baseline is judged part by part, and only for an exact image and target."""
import evidence
from ferox_image.documents import parse_json
from ferox_image.zero_profile import judge

ticket = evidence.Ticket(
    "VER-004", "Zero-profile baseline assertions",
    limits=("The observations are made up. Those of the real image are in the receipts VER-004 in tests/boot/observed.",))
SEEN = "tests/evidence/fixtures/zero-profile.json"


def verdicts(work, edit=lambda seen: None) -> dict:
    observation = parse_json((work / "zero-profile.json").read_bytes())
    edit(observation)
    return {part: item["verdict"] if item["reason"] is None else f"{item['verdict']}: {item['reason']}"
            for part, item in judge(observation).items()}


PASS = {part: "Pass" for part in ("zero-profiles", "no-desktop", "local-console", "no-remote-step", "local-administration")}


@ticket.reference("Judge an offline start to the local console without a profile.", expected="Each part has its own verdict.",
                  require=PASS, inputs=(SEEN,))
def baseline(work):
    return verdicts(work)


@ticket.contrasting("Let the start bring a desktop up without a word.", expected="Only the affected part fails.",
                    require=PASS | {"no-desktop": "Fail: a desktop started: display-manager.service, graphical-session.target"},
                    inputs=(SEEN,))
def silent_desktop(work):
    return verdicts(work, lambda item: item["seen"]["started"].extend(["display-manager.service", "graphical-session.target"]))


@ticket.contrasting("Demand a remote sign-in: wait for the network, and ask for an account before the prompt.",
                    expected="Only the affected parts fail.",
                    require=PASS | {"no-remote-step": "Fail: asks for the network or a remote sign-in: network-online.target, sssd.service",
                                    "local-console": "Fail: 2 entries were needed before the prompt"}, inputs=(SEEN,))
def remote_sign_in(work):
    def edit(item):
        item["seen"]["started"] += ["network-online.target", "sssd.service"]
        item["seen"]["login"]["typed"] = 2
    return verdicts(work, edit)


@ticket.contrasting("Take the image's digest out of a copy of the observation.",
                    expected="Inadequate evidence is reported explicitly and fills no result.",
                    require={part: "Not run: no exact image" for part in PASS}, inputs=(SEEN,))
def no_artifact(work):
    return verdicts(work, lambda item: item.pop("image"))


@ticket.contrasting("Take one observation out of a copy.", expected="Its part stays not run. Nothing else changes.",
                    require=PASS | {"local-administration": "Not run: rootAccount was not observed"}, inputs=(SEEN,))
def no_observation(work):
    return verdicts(work, lambda item: item["seen"].pop("rootAccount"))


@ticket.contrasting("Judge a guest that had a network card.", expected="Local access without a connection is not shown.",
                    require=PASS | {"no-remote-step": "Fail: the guest was not offline, it had lo, enp0s2"}, inputs=(SEEN,))
def with_network(work):
    return verdicts(work, lambda item: item["seen"]["interfaces"].append("enp0s2"))


@ticket.contrasting("Start the units that refresh the package lists and choose mirrors, without a wait for the network.",
                    expected="Only the affected part fails.",
                    require=PASS | {"no-remote-step": "Fail: asks a repository: pacman-sync.service, reflector.service"},
                    inputs=(SEEN,))
def repository_first(work):
    return verdicts(work, lambda item: item["seen"]["started"].extend(["pacman-sync.service", "reflector.service"]))
