"""BRG-002: who asked an optional part before the login, judged from counted calls."""
import evidence
from ferox_image.documents import parse_json
from ferox_image.integration import boundary, network_attempts

SEEN = "tests/evidence/fixtures/integration.json"
ticket = evidence.Ticket(
    "BRG-002", "Prelogin client boundary comparison", limits=
    ("The observations are made up. Those of the real image are in the receipts BRG-002 and in "
     "tests/boot/observed/prelogin-client-boundary-comparison.json, and the same code judged them.",))


def judged(work, edit=lambda seen: None) -> dict:
    observation = parse_json((work / "integration.json").read_bytes())["boundary"]
    edit(observation)
    return boundary(observation)


@ticket.reference("Judge a start in which nothing asked for scud or glint until ferox-status did.",
                  expected="The boundary holds: no early call, no service started, and both parts reported as unavailable.",
                  require={"verdict": "Pass", "reasons": []}, inputs=(SEEN,))
def quiet_start(work):
    return judged(work)


@ticket.contrasting(
    "Let the login ask scud, let a service try the network before the question, and let the question start a service.",
    expected="Each is a regression, and the early client is named.", require={
        "client": ["Fail", ["early client: systemd of serial-getty@ttyS0.service asked scud before the login was done"]],
        "network": ["Fail", ["2 attempts to use the network, beforeQuery"]], "service": ["Fail", ["the question started scud.service"]]
    }, inputs=(SEEN,))
def early_clients(work):
    def call(item):
        for moment in ("atPrompt", "beforeQuery"):
            item["seen"][moment]["calls"]["scud"].append("systemd of serial-getty@ttyS0.service")

    def network(item):
        for moment in ("beforeQuery", "afterQuery"):
            item["seen"][moment]["network"] = 2
    seen = {"client": judged(work, call), "network": judged(work, network),
            "service": judged(work, lambda item: item["seen"]["startedByQuery"].append("scud.service"))}
    return {name: [one["verdict"], one["reasons"]] for name, one in seen.items()}


@ticket.contrasting("Take the digest of the image, the boot ID or the counters at the prompt out of the observation.",
                    expected="Not run, with what is missing.", require={
                        "image": ["Not run", ["no exact image"]], "bootId": ["Not run", ["no exact bootId"]],
                        "atPrompt": ["Not run", ["atPrompt was not observed"]]}, inputs=(SEEN,))
def withheld(work):
    seen = {name: judged(work, lambda item, name=name: (item if name in item else item["seen"]).pop(name))
            for name in ("image", "bootId", "atPrompt")}
    return {name: [one["verdict"], one["reasons"]] for name, one in seen.items()}


def tables(four: str = "", six: str = "") -> int:
    """The attempts in the kernel's tables, after a change of the zeros in one of them."""
    text = ("Ip: InReceives OutNoRoutes\nIp: 0 0\nTcp: ActiveOpens PassiveOpens\nTcp: 0 0\nUdp: InDatagrams OutDatagrams\nUdp: 0 0\n"
            "Ip6OutNoRoutes                  \t0\nUdp6OutDatagrams                \t0\n")
    for change in filter(None, (four, six)):
        name = change.split()[0]
        text = "".join(f"{change}\n" if line.startswith(f"{name} ") and line.endswith("0") else f"{line}\n" for line in text.splitlines())
    return network_attempts(text)


@ticket.contrasting(
    "Count in the kernel's tables what a guest without a network card tried: three connections over IPv4, one over IPv6, and one "
    "datagram over IPv6. Then leave the table of IPv6 out.",
    expected="Attempts count for both versions of IP, not only what was sent. A table that is missing is no zero.", require={
        "quiet": 0, "ipv4": 3, "connectionOverIpv6": 1, "datagramOverIpv6": 1, "withoutTheTable": "refused"}, inputs=(SEEN,))
def failed_attempts(work):
    try:
        without = network_attempts("Ip: InReceives OutNoRoutes\nIp: 0 0\nTcp: ActiveOpens\nTcp: 0\nUdp: OutDatagrams\nUdp: 0\n")
    except KeyError:
        without = "refused"
    return {"quiet": tables(), "ipv4": tables(four="Ip: 0 3"), "connectionOverIpv6": tables(six="Ip6OutNoRoutes 1"),
            "datagramOverIpv6": tables(six="Udp6OutDatagrams 1"), "withoutTheTable": without}
