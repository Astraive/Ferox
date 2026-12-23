"""OSB-160: the image has no machine ID of its own."""
import evidence
import build_records

ticket = evidence.Ticket(
    "OSB-160", "Redacted session comparison",
    limits=("Checks the rule of the build on a made-up root. The comparison of three started sessions is in the "
            "receipts in tests/boot/observed.",))


def machine_id_problems(work, text):
    path = work / "root/etc/machine-id"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return [problem for problem in build_records.check_root(work / "root") if "machine-id" in problem]


@ticket.reference("Leave the machine ID to each start.", expected="Each session makes its own identity.",
                  require={"problems": []}, inputs=())
def uninitialized(work):
    return {"problems": machine_id_problems(work, "uninitialized\n")}


@ticket.contrasting("Put a fixed, made-up machine ID into the root.",
                    expected="Reject the persistent identifier in the base.",
                    require={"problems": ["/etc/machine-id would be the same on every machine"]}, inputs=())
def fixed_marker(work):
    return {"problems": machine_id_problems(work, "0123456789abcdef0123456789abcdef\n")}
