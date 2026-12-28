"""Which tool worked in which stage of a build: image/build-stages.json, joined with the tools that the build really had.

The recipe of the build root is read too, so that a program which it calls and the table does not name is found.
"""
from collections.abc import Mapping
import re

from .documents import Diagnostic, Refusal, parse_json, refuse
from .lock import NAME, Fields

KIND = "ferox-build-stages"
# Words of bash that begin a command and are no program of a package.
KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "command", "!", "time"}
BUILTINS = {"", "[[", "((", "for", "case", "esac", "done", "fi", "}", "local", "readonly", "export", "return", "exit", "echo", "printf",
            "read", "mapfile", "cd", "shift", "set", ":", "true", "false", "umask", "trap", "wait", "unset"}


def decode(data: bytes) -> dict:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "kind schemaVersion programs stages")
    if top.value.get("kind") != KIND or top.value.get("schemaVersion") != 1:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}, version 1")
    programs = Fields(found, top.value.get("programs"), ("programs",), " ".join(top.value.get("programs") or ()))
    for name in programs.value:
        programs.names(name)
    for name, row in (top.value.get("stages") or {}).items():
        fields = Fields(found, row, ("stages", name), "runs use host buildRoot")
        for key in ("runs", "use"):
            fields.text(key)
        for key in ("host", "buildRoot"):
            fields.strings(key, NAME)
    if found:
        raise Refusal(found)
    return top.value


def functions(recipe: str) -> dict[str, list[str]]:
    """The functions of a bash script that begin and end at the left margin, each with the commands it starts.

    Good for this recipe, not for every script: quoted text and patterns of "case" are left out.
    """
    joined = re.sub(r"\\\n", " ", re.sub(r"^\s*#.*$", "", recipe, flags=re.MULTILINE))
    result = {}
    for name, body in re.findall(r"^(\w+)\(\) \{\n(.*?)^\}", joined, flags=re.MULTILINE | re.DOTALL):
        body = re.sub(r"\$?'[^']*'|\"[^\"]*\"", lambda text: text[0].strip('"') if "$(" in text[0] else "Q",
                      re.sub(r"(?<=\s)#.*", "", body))
        inner = re.findall(r"^\s+(\w+)\(\) \{", body, flags=re.MULTILINE)
        body = re.sub(r"^\s+\w+\(\) \{", "", body, flags=re.MULTILINE)
        body = re.sub(r"\$\{[^}]*\}|\$\(\(.*?\)\)", "X", body)
        commands = []
        for part in re.split(r"\n|\|\|?|&&|;;?|\$\(|[<>]\(|(?<=\s)[{(](?=\s)", body):
            words = part.split()
            while words and (words[0] in KEYWORDS or re.match(r"[A-Za-z_]\w*\+?=", words[0])):
                words.pop(0)
            word = words[0] if words else ""
            if word not in BUILTINS and re.fullmatch(r"[A-Za-z][\w.-]*", word):
                commands.append(word)
        result[name] = [word for word in dict.fromkeys(commands) if word not in inner or f"command {word}" in body]
    return result


def called(recipe: str, stage: str) -> list[str]:
    """Every program that a stage of the recipe starts, through its functions."""
    known, waiting, seen, programs = functions(recipe), [stage], set(), []
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        for word in known[name]:
            waiting.append(word) if word in known else programs.append(word)
    return sorted(set(programs))


def join(table: Mapping, recipe: str, tools: Mapping[str, Mapping], locked: Mapping[str, str]) -> dict[str, dict]:
    """Every stage with the identity of each tool that works in it. A tool without one makes the record incomplete.

    `tools` is what the build measured. `locked` are the versions of the build root's packages, for small helpers that
    image/toolchain.json does not pin by their files. What mkarchiso itself starts is in the table by review, not by a trace.
    """
    found: list[Diagnostic] = []
    owner = {program: tool for tool, programs in table["programs"].items() for program in programs}
    result = {}
    for name, row in table["stages"].items():
        if row["runs"].endswith("chroot-build.sh"):
            for program in called(recipe, name):
                if (tool := owner.get(program, program)) not in row["buildRoot"]:
                    found.append(Diagnostic("unnamed-helper", f"/stages/{name}", f"{row['runs']} starts it, and the table does not "
                                            "name it", subject=program, related=(tool,)))
        measured = {tool: tools["buildRoot"].get(tool) or (f"{tool} {locked[tool]}" if tool in locked else None)
                    for tool in row["buildRoot"]}
        host = {tool: tools["host"].get(tool) for tool in row["host"]}
        found += [Diagnostic("incomplete-context", f"/stages/{name}", "the build has no identity of it", subject=tool)
                  for tool, identity in (*measured.items(), *host.items()) if not identity]
        result[name] = {"runs": row["runs"], "host": host, "buildRoot": measured}
    if found:
        raise Refusal(found)
    return result
