"""OSB-045: a verification result counts only for the object that it names."""
import evidence
from lab import FIXTURE, Lab, proof
from ferox_image.admit import admit, check, publish

ticket = evidence.Ticket(
    "OSB-045", "Artifact-to-proof binding report",
    limits=("A proof is a record, not a signature: someone who can write the input directory can write a proof. "
            "The digests are therefore always compared with the lock as well.",))


@ticket.reference("Read the proof of a matching artifact.",
                  expected="It names the artifact, the signature and the revision of the policy.",
                  require={"object": "sha256:6f7ab74e669de804ca6e5599e11f4939363ad6e88b64c1d21536f2253dca105c",
                           "isLockedObject": True, "namesSignature": True, "policyIsCurrent": True,
                           "state": "verified"}, inputs=(FIXTURE,))
def matching_proof(work):
    with Lab(work) as lab:
        lab.fill()
        report = lab.admit("bound.json")
        result = proof(report, "image:core/app")
        return result | {"isLockedObject": result["object"] == next(
            package.digest for package in lab.lock.packages if package.key == "image:core/app"),
            "namesSignature": result["signature"].startswith("sha256:"),
            "policyIsCurrent": result["policy"] == report["policy"]}


@ticket.contrasting("Give app the valid proof of leaf in an admitted input directory; then give all proofs an older "
                    "policy revision.",
                    expected="The directory is held, although each proof is well formed.",
                    require={"before": [], "otherArtifact": [["unbound-proof", "image:core/app"]],
                             "olderPolicy": ["unbound-proof"]}, inputs=(FIXTURE,))
def other_artifact(work):
    with Lab(work) as lab:
        store, output = lab.fill(), lab.stores / "inputs"
        publish(admit(lab.lock, store), store, output)
        marker = output / "admission.json"
        original = marker.read_bytes()

        def held(name, edit):
            evidence.changed(marker, "changed.json", edit).decode()
            (output / "changed.json").replace(marker)
            (work / name).write_bytes(marker.read_bytes())
            found = evidence.refusals(lambda: check(lab.lock, output))
            marker.write_bytes(original)
            return found

        def swap(report):
            rows = {row["key"]: row for row in report["inputs"]}
            rows["image:core/app"]["proof"] = rows["image:core/leaf"]["proof"]

        def age(report):
            for item in report["proofs"].values():
                item["policy"] = "sha256:" + "0" * 64

        return {"before": evidence.refusals(lambda: check(lab.lock, output)),
                "otherArtifact": [[item["code"], item["subject"]] for item in held("swapped.json", swap)],
                "olderPolicy": sorted({item["code"] for item in held("older-policy.json", age)})}
