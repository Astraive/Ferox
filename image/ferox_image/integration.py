"""That a start works without Scud, Glint and a registry: who asked for them before the login, and whether any was there.

A judgement needs the image, the target and the start that it was observed in. Without one of them it is "Not run".
"""
from collections.abc import Iterable, Mapping
import re

from .documents import canonical_bytes, sha256
from .root_ledger import PROFILE_STATE

IDENTITY = {"image": r"sha256:[0-9a-f]{64}", "revision": r"[0-9a-f]{40}", "target": r"[a-z0-9-]+", "bootId": r"[0-9a-f-]{36}"}
NAMES = re.compile(r"scud|glint", re.IGNORECASE)
# TCP connections and UDP datagrams that programs tried to send, also those that found no way out. "Tcp" counts both versions
# of IP, but only once there is a route. What fails over IPv6, and datagrams over it, are in a table of their own.
NETWORK = {"Tcp": ("ActiveOpens",), "Udp": ("OutDatagrams",), "Ip": ("OutNoRoutes",)}  # /proc/net/snmp
NETWORK_6 = ("Ip6OutNoRoutes", "Udp6OutDatagrams")  # /proc/net/snmp6
# Only those lines, because the whole tables are long for a serial console.
NETWORK_COMMAND = f"grep -hE '^(({'|'.join(NETWORK)}):|({'|'.join(NETWORK_6)})[[:space:]])' /proc/net/snmp /proc/net/snmp6"


def native_inventory(listed: str) -> dict:
    """The identity of what `pacman -Q` says, or of the same lines from the input lock."""
    rows = sorted(line for line in listed.splitlines() if line)
    return {"identity": sha256(canonical_bytes(rows)), "packages": len(rows)}


def network_attempts(counters: str) -> int:
    """The sum of what NETWORK_COMMAND printed. A counter that is not there is an error, never a zero."""
    lines = [line.split() for line in counters.splitlines()]
    pairs, single = [line for line in lines if line[0].endswith(":")], dict(line for line in lines if not line[0].endswith(":"))
    tables = {names[0].rstrip(":"): dict(zip(names[1:], values[1:])) for names, values in zip(pairs[::2], pairs[1::2])}
    return sum(int(tables[table][name]) for table, names in NETWORK.items() for name in names) + sum(int(single[name]) for name in NETWORK_6)


def gaps(observation: Mapping, needed: Iterable[str]) -> list[str]:
    seen = observation.get("seen", {})
    return [f"no exact {name}" for name, form in IDENTITY.items() if not re.fullmatch(form, str(observation.get(name, "")))] + [
        f"{name} was not observed" for name in needed if name not in seen]


def boundary(observation: Mapping) -> dict:
    """Did anything ask an optional part before the first explicit question, and did the prompt or the answer wait for one?

    `atPrompt` and `beforeQuery` have a list of calls for each part, by who made them, and the attempts to use the network.
    """
    if missing := gaps(observation, ("prompt", "atPrompt", "beforeQuery", "afterQuery", "answers", "startedByQuery")):
        return {"verdict": "Not run", "reasons": missing}
    seen, reasons = observation["seen"], []
    for moment in ("atPrompt", "beforeQuery"):
        for part, calls in seen[moment]["calls"].items():
            reasons += [f"early client: {caller} asked {part} before the login was done" for caller in calls
                        if f"early client: {caller} asked {part} before the login was done" not in reasons]
        if seen[moment]["network"]:
            reasons.append(f"{seen[moment]['network']} attempts to use the network, {moment}")
    if not seen["prompt"]:
        reasons.append("no prompt")
    reasons += [f"the question started {unit}" for unit in seen["startedByQuery"]]
    if seen["afterQuery"]["network"] > seen["beforeQuery"]["network"]:
        reasons.append("the question used the network")
    reasons += [f"{part} was not reported as unavailable: {said}" for part, said in seen["answers"].items()
                if not said.startswith("unavailable: ")]
    return {"verdict": "Fail" if reasons else "Pass", "reasons": reasons}


def witness(observation: Mapping, locked: Mapping[str, str]) -> dict:
    """May this start count as evidence that a terminal boot needs no optional part?

    "absent": none was there, and the native inventory is the locked one. "disqualified": something else was there, whether it
    was used or not. That says nothing against the start itself, which `boot` keeps apart.
    """
    if missing := gaps(observation, ("prompt", "medium", "volumes", "programs", "units", "files", "package", "inventory", "endBootId")):
        return {"verdict": "Not run", "reasons": missing, "boot": "not judged"}
    seen, reasons = observation["seen"], []
    if seen["endBootId"] != observation["bootId"]:
        reasons.append("the observations are of two starts")
    reasons += [f"another volume is attached: {row['name']}, {row['type'] or 'no file system'}, label {row['label'] or 'none'}"
                for row in seen["volumes"] if row["name"] != seen["medium"]]
    # systemd names a device unit after the label of each volume. That is the volume above once more, and no part's own unit.
    reasons += [f"{kind} of an optional part: {name}" for kind in ("programs", "units", "files") for name in seen[kind]
                if NAMES.search(name) and not (kind == "units" and name.endswith(".device"))]
    reasons += [f"a selected profile: {name}" for name in seen["files"] if PROFILE_STATE.fullmatch(name.lstrip("/"))]
    name, version = seen["package"]["name"], seen["package"]["version"]
    if locked.get(name) != version or seen["package"]["altered"]:
        reasons.append(f"{name} is {version} with {seen['package']['altered']} altered files, the lock has {locked.get(name)}")
    if seen["inventory"] != native_inventory("\n".join(f"{name} {version}" for name, version in locked.items())):
        reasons.append("the native inventory is not the locked one")
    return {"verdict": "disqualified" if reasons else "absent", "reasons": reasons,
            "boot": "reached the prompt" if seen["prompt"] else "no prompt"}


def comparison(ticket: str, observation: Mapping, generation: object, inventory: object, cases: Mapping[str, Mapping],
               calls: object) -> dict:
    """Both cases of a ticket in one document, from which a reviewer can repeat the judgements."""
    return {"kind": "ferox-comparison", "schemaVersion": 1, "ticket": ticket, "image": observation["image"],
            "revision": observation["revision"], "target": observation["target"], "bootGeneration": generation,
            "nativeInventory": inventory, "providerCalls": calls, "cases": cases}
