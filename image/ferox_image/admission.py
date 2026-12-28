"""Which computers Ferox may be tested on, and what a receipt from one of them says. See docs/architecture/hardware-targets.md.

Nothing here approves a target. Only a row that names the owner's decision is admitted, and everything else stays
Blocked or Not run. A receipt counts for one function of one target, and never for a similar one.
"""
from collections.abc import Mapping
import re

from .documents import Diagnostic, Refusal, parse_json, pointer, refuse
from .lock import MISSING, NAME, RELATIVE_PATH, Fields

KIND = "ferox-hardware-targets"
MODALITIES = ("vm", "physical", "cloud")
STATUSES = ("admitted", "proposed", "excluded")
SCOPES = ("first-candidate", "long-term")
LAYERS = ("base", "optional-profile")
DECISION = r"https://github\.com/Astraive/Ferox/(?:issues|pull)/\d+#[a-z]+-?\d+"

# Things that name one computer, its place or its user. They are refused also inside a field that may be shared.
PRIVATE = {
    "a hardware or network address": r"(?i)\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b|\b\d{1,3}(?:\.\d{1,3}){3}\b"
        r"|(?<![\w:])(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?::[0-9a-f:]*)(?!\w)",
    "a unique number": r"(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b",
    "an e-mail address": r"\S+@\S+\.\S+",
    "a path in a home directory": r"(?i)[/\\](?:home|root|users)[/\\]|~[/\\]",
    "more than one line": r"[\r\n]",
}
LONGEST = 200  # characters of a value that may be shared; a log or a list is longer


def decode(data: bytes) -> dict:
    """Read the table. The result is the document itself, with `classes` and `targets` by their id."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "kind schemaVersion consent sharing operatingModel classes targets")
    if top.value.get("kind") != KIND or top.value.get("schemaVersion") != 1:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}, version 1")
    consent = Fields(found, top.value.get("consent"), ("consent",), "always never")
    sharing = Fields(found, top.value.get("sharing"), ("sharing",), "allowed never")
    model = Fields(found, top.value.get("operatingModel"), ("operatingModel",), "undecided notAuthorized")
    classes, targets = {}, {}
    for number, item in enumerate(top.items("classes")):
        fields = Fields(found, item, ("classes", number), "id scope purpose intake functions notCovered")
        identity = fields.text("id", NAME)
        fields.subject = identity
        fields.text("scope", choices=SCOPES)
        fields.text("purpose")
        if identity in classes:
            fields.wrong("duplicate-identity", "id", "two classes have this id")
        classes[identity] = {**fields.value, "intake": pairs(fields, "intake"), "notCovered": pairs(fields, "notCovered"),
                             "functions": functions_of(found, fields)}
    for number, item in enumerate(top.items("targets")):
        fields = Fields(found, item, ("targets", number), "id class modality status decision evidenceOwner machine note")
        identity = fields.text("id", NAME)
        fields.subject = identity
        if identity in targets:
            fields.wrong("duplicate-identity", "id", "two targets have this id")
        name, status = fields.text("class", NAME), fields.text("status", choices=STATUSES)
        fields.text("modality", choices=MODALITIES)
        fields.text("evidenceOwner")
        fields.text("note")
        machine = fields.strings("machine")
        if name and name not in classes:
            fields.wrong("unknown-class", "class", f"{name} is not declared")
        decided = fields.value.get("decision") is not None
        if decided:
            fields.text("decision", DECISION if status == "admitted" else rf"{DECISION}|{RELATIVE_PATH}")
        if status == "admitted" and not (decided and machine):
            fields.wrong("missing-decision", "decision", "an admitted target needs the owner's decision and an exact machine")
        targets[identity] = {**fields.value, "machine": machine}
    if found:
        raise Refusal(found)
    return {"consent": {"always": pairs(consent, "always"), "never": pairs(consent, "never")},
            "sharing": {"allowed": pairs(sharing, "allowed"), "never": pairs(sharing, "never")},
            "operatingModel": {name: pairs(model, name) for name in ("undecided", "notAuthorized")},
            "classes": classes, "targets": targets}


def pairs(fields: Fields, key: str) -> dict[str, str]:
    """An object of names, each with its explanation."""
    value = fields.value.get(key, {})
    if not isinstance(value, dict) or not all(isinstance(text, str) and text.strip() for text in value.values()):
        fields.wrong("wrong-type", key, "must be an object with an explanation for each name")
        return {}
    return value


def functions_of(found: list[Diagnostic], owner: Fields) -> dict[str, dict]:
    functions = {}
    for number, item in enumerate(owner.items("functions")):
        fields = Fields(found, item, (*owner.path, "functions", number),
                        "id layer needed evidence criteria success failure", subject=owner.subject)
        identity = fields.text("id", NAME)
        layer = fields.text("layer", choices=LAYERS)
        fields.text("success")
        fields.text("failure")
        evidence, criteria = fields.strings("evidence"), fields.strings("criteria")
        if not evidence or not criteria or set(evidence) - set(MODALITIES):
            fields.wrong("invalid-value", "evidence", f"needs a criterion and one of {', '.join(MODALITIES)}")
        if identity in functions:
            fields.wrong("duplicate-identity", "id", "two functions of a class have this id")
        if not isinstance(fields.value.get("needed"), bool):
            fields.wrong("wrong-type", "needed", "must be true or false")
        elif fields.value["needed"] and layer == "optional-profile":
            fields.wrong("optional-tool-required", "needed", "the base system may not depend on a tool that a person chooses")
        functions[identity] = fields.value
    return functions


def verdict(table: Mapping, target: str, function: str, receipt: Mapping | None = None) -> dict:
    """What is known about one function of one target. Without a fitting receipt that is "Not run", never a pass."""
    row = table["targets"].get(target)
    if row is None:
        raise refuse("unknown-target", "/target", "nobody declared this target", subject=target)
    if function in table["operatingModel"]["notAuthorized"]:
        raise refuse("not-authorized", "/function", table["operatingModel"]["notAuthorized"][function], subject=function)
    group = table["classes"][row["class"]]
    if function not in group["functions"]:
        raise refuse("not-covered", "/function",
                     group["notCovered"].get(function, f"the class {row['class']} says nothing about it"), subject=function)
    if row["status"] != "admitted":
        raise refuse("not-admitted", "/target", f"the target is {row['status']}; the owner has not admitted it", subject=target)
    wanted = group["functions"][function]
    answer = {"target": target, "function": function, "scope": group["scope"], "supported": False}
    if receipt is None:
        return {**answer, "verdict": "Not run"}
    check_shape(receipt)
    found = []
    seen = receipt["target"]
    if seen["id"] != target:  # another machine can have every value of this one, and more
        found.append(Diagnostic("other-target", "/target/id", "the receipt is about another target", seen["id"], (target,)))
    if receipt["criterionId"] not in wanted["criteria"]:
        found.append(Diagnostic("other-function", "/criterionId", "the receipt is about something else",
                                receipt["criterionId"], tuple(wanted["criteria"])))
    if seen["modality"] not in wanted["evidence"] or seen["modality"] != row["modality"]:
        found.append(Diagnostic("wrong-modality", "/target/modality", "this function cannot be seen that way on this target",
                                seen["modality"], tuple(wanted["evidence"])))
    # As whole words, or 8.2.2 would also be found in 8.2.20.
    other = tuple(value for value in row["machine"]
                  if not re.search(rf"(?<![\w.-]){re.escape(value)}(?![\w-]|\.\d)", seen["configuration"]))
    if other:
        found.append(Diagnostic("other-machine", "/target/configuration",
                                "the receipt comes from another machine or revision", target, other))
    if found:
        raise Refusal(found)
    return {**answer, "verdict": receipt["observation"]["verdict"], "subject": receipt["subject"].get("sha256"),
            "revision": receipt["source"]["revision"]}


def check_shape(receipt: object) -> None:
    """What a verdict reads of a receipt has to be there. scripts/validate-verification-receipt.py checks all of its form."""
    found: list[Diagnostic] = []
    top = Fields(found, receipt, (), "criterionId source subject target observation", "schemaVersion procedure dispositions")
    top.text("criterionId")
    for name, required, optional in (("source", "revision", ""), ("target", "id modality configuration", ""),
                                     ("observation", "verdict", "capturedAt evidencePointer result limitations rationale")):
        part = Fields(found, top.value.get(name, MISSING), (name,), required, optional)
        for key in required.split():
            part.text(key)
    Fields(found, top.value.get("subject", MISSING), ("subject",), "", "kind identity sha256").optional_text("sha256")
    if found:
        raise Refusal(found)


def an_object(value: object) -> Mapping:
    if not isinstance(value, dict):
        raise refuse("wrong-type", "/", "must be an object")
    return value


def intake(table: Mapping, request: Mapping) -> dict:
    """Is a request to test on a real computer or in a cloud complete enough to ask the owner? It never admits one."""
    name = an_object(request).get("target")
    row = table["targets"].get(name) if isinstance(name, str) else None
    if row is None:
        raise refuse("unknown-target", "/target", "nobody declared this target", subject=str(request.get("target")))
    if row["status"] == "excluded":
        raise refuse("excluded", "/target", row["note"], subject=row["id"])
    needed = {**table["consent"]["always"], **table["classes"][row["class"]]["intake"]}
    found = [Diagnostic("blocked", pointer(name), why, row["id"]) for name, why in needed.items()
             if not isinstance(request.get(name), str) or not request[name].strip()]
    found += [Diagnostic("forbidden", pointer(name), table["consent"]["never"][name], row["id"])
              for name in table["consent"]["never"] if request.get(name) is not False]
    found += [Diagnostic("unknown-field", pointer(name), "the intake does not define this field", row["id"])
              for name in sorted(request.keys() - {"target", *needed, *table["consent"]["never"]})]
    if found:
        raise Refusal(found)
    return {"target": row["id"], "answer": "ready to ask the owner", "status": row["status"], "verdict": "Not run"}


def shareable(table: Mapping, record: Mapping) -> dict:
    """The record, if every field of it may leave the lab. One that may not refuses the whole record."""
    allowed, never = table["sharing"]["allowed"], table["sharing"]["never"]
    found = [Diagnostic("not-shareable", pointer(name), never.get(name, "it is not on the list of what may be shared"))
             for name in an_object(record) if name not in allowed]
    for name in record.keys() & allowed.keys():
        if not isinstance(record[name], str):
            found.append(Diagnostic("wrong-type", pointer(name), "must be a short text, not a collection of data"))
            continue
        if len(record[name]) > LONGEST:
            found.append(Diagnostic("too-long", pointer(name), f"must have at most {LONGEST} characters"))
        found += [Diagnostic("private-value", pointer(name), f"it holds {what}") for what, pattern in PRIVATE.items()
                  if re.search(pattern, record[name])]
    if found:
        raise Refusal(sorted(found, key=lambda item: (item.path, item.code, item.message)))
    return dict(record)
