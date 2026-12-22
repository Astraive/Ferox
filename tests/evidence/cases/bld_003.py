"""BLD-003: only verified bytes become eligible, whatever name the cache has them under."""
import evidence
from lab import FIXTURE, Lab, proof, reasons, states, with_signature

ticket = evidence.Ticket(
    "BLD-003", "Eligible list of the input verifier",
    limits=("The keys and packages are made up. check-image-inputs.yml verifies the real packages with the locked "
            "archlinux-keyring.",
            "The keyring package is trusted because the lock pins it. No key was added or replaced."))
EVERYTHING = ["artifact:bootstrap", "build:core/archlinux-keyring", "build:core/leaf", "build:extra/tool",
              "image:core/app", "image:core/leaf", "image:core/view-basic", "image:extra/radio-firmware",
              "index:core", "index:extra"]


def eligible(report: dict) -> list[str]:
    return sorted(key for key, state in states(report).items() if state == "admitted")


@ticket.reference("Verify the untouched fixture.",
                  expected="Every input is eligible, and nothing else.",
                  require={"state": "admitted", "eligible": EVERYTHING, "findings": []}, inputs=(FIXTURE,))
def nominal(work):
    with Lab(work) as lab:
        lab.fill()
        report = lab.admit("nominal.json")
    return {"state": report["state"], "eligible": eligible(report), "findings": reasons(report, "findings"),
            "policy": report["policy"], "app": proof(report, "image:core/app")}


@ticket.contrasting("Alter the stored app; sign it with a key that nobody vouches for; leave its signature out. "
                    "The name in the store stays the same.",
                    expected="App is not eligible, with a reason for each case. The rest stays eligible.",
                    require={"reasons": {"altered": ["content-mismatch"], "unknownKey": ["unknown-key"],
                                         "withoutSignature": ["missing-verification-material"]},
                             "notEligible": {name: ["image:core/app"]
                                             for name in ("altered", "unknownKey", "withoutSignature")}},
                    inputs=(FIXTURE,))
def three_rejections(work):
    result = {"reasons": {}, "notEligible": {}, "states": {}}
    with Lab(work) as lab:
        lab.fill("altered")
        file = lab.file("image:core/app", "altered")
        file.write_bytes(file.read_bytes().replace(b"content of app", b"content of ape"))
        stranger = (lab.root / "stranger/app.sig").read_bytes()
        cases = {"altered": (lab.lock, "altered"), "unknownKey": with_signature(lab, "unknown-key", "app", stranger),
                 "withoutSignature": with_signature(lab, "without-signature", "app", None)}
        for name, (lock, store) in cases.items():
            report = lab.admit(f"{name}.json", store, lock)
            result["reasons"][name] = [item["code"] for item in report["findings"]]
            result["states"][name] = proof(report, "image:core/app")["state"]
            result["notEligible"][name] = [key for key in EVERYTHING if key not in eligible(report)]
    return result
