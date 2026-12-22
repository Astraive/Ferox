"""OSB-050: a verification that did not finish leaves nothing that looks finished."""
from dataclasses import replace

import evidence
from lab import FIXTURE, Lab
from ferox_image.admit import admit, check, publish, required

ticket = evidence.Ticket(
    "OSB-050", "Admission checkpoint comparison",
    limits=("The interruption is an exception between two objects, as Ctrl-C causes it. A power failure while the "
            "directory is renamed was not tried.",))


@ticket.reference("Admit a set with every mandatory check present.",
                  expected="The eligible set equals the locked set, and the directory has its marker.",
                  require={"eligibleIsLocked": True, "marker": True, "files": 16, "problems": []}, inputs=(FIXTURE,))
def complete_set(work):
    with Lab(work) as lab:
        store, output = lab.fill(), lab.stores / "inputs"
        admission = admit(lab.lock, store)
        publish(admission, store, output)
        eligible = [row["key"] for row in admission.inputs if row["state"] == "admitted"]
        (work / "admission.json").write_bytes((output / "admission.json").read_bytes())
        return {"eligible": eligible, "eligibleIsLocked": set(eligible) == {
            *(f"index:{index.repository}" for index in lab.lock.snapshot.indexes),
            *(f"artifact:{artifact.role}" for artifact in lab.lock.artifacts),
            *(package.key for package in lab.lock.packages)},
            "marker": (output / "admission.json").is_file(), "files": check(lab.lock, output),
            "problems": evidence.refusals(lambda: check(lab.lock, output))}


@ticket.contrasting("Stop between two required packages; publish what was checked until then; use a directory without "
                    "its marker.",
                    expected="No marker for the partial set, by any of these ways.",
                    require={"stopped": True, "left": [], "partialRefused": ["incomplete-admission"],
                             "unchecked": ["image:core/app", "image:core/view-basic", "image:extra/radio-firmware"],
                             "withoutMarker": ["incomplete-admission"]}, inputs=(FIXTURE,))
def interrupted_set(work):
    with Lab(work) as lab:
        store, output = lab.fill(), lab.stores / "inputs"
        lines, stopped = [], False

        def stop(line):
            lines.append(line)
            if line == "verified: tool-0.9-2-x86_64.pkg.tar":
                raise KeyboardInterrupt

        try:
            publish(admit(lab.lock, store, stop), store, output)
        except KeyboardInterrupt:
            stopped = True
        whole = admit(lab.lock, store)
        late = ("image:core/app", "image:core/view-basic", "image:extra/radio-firmware")
        partial = replace(whole, proofs={key: proof for key, proof in whole.proofs.items() if key not in late})
        refused = evidence.refusals(lambda: publish(partial, store, output))
        left = [path.name for path in lab.stores.iterdir() if path.name.startswith("inputs")]
        publish(whole, store, output)
        (output / "admission.json").unlink()
        return {"checkedBeforeTheStop": lines, "stopped": stopped, "left": left,
                "partialRefused": sorted({item["code"] for item in refused}),
                "unchecked": [item["subject"] for item in refused if item["subject"] in required(lab.lock)],
                "withoutMarker": [item["code"] for item in evidence.refusals(lambda: check(lab.lock, output))]}
