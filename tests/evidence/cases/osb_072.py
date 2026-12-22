"""OSB-072: only the configuration that the kernel itself carries is accepted."""
import evidence
from ferox_image.kernel import bound_configuration, decode_baseline

ticket = evidence.Ticket(
    "OSB-072", "Configuration binding receipt",
    limits=("The workflow check-kernel-records.yml read the configuration out of the locked package's boot image and "
            "found the same bytes in linux-headers and in the recipe. This case compares digests only.",
            "The other build is a changed copy of the same file, not a second real package."))
BASELINE, CONFIG = "image/kernel/baseline.json", "image/kernel/config.x86_64"


@ticket.reference("Read the configuration that belongs to the reviewed kernel.",
                  expected="Retain its origin and full digest.",
                  require={"digest": "sha256:8cd138e323903cbed284b44296e2c25905dc99eed8ecc85bf56fd5664e93b8fd",
                           "origins": 3, "options": 10697}, inputs=(BASELINE, CONFIG))
def matching_configuration(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    options = bound_configuration(baseline, (work / "config.x86_64").read_bytes())
    return {"digest": baseline.configuration.digest, "origin": baseline.configuration.origin,
            "origins": len(baseline.configuration.origin), "kernel": baseline.build.kernel, "options": len(options)}


@ticket.contrasting("Provide the configuration of another build of the same version, made with another compiler.",
                    expected="Reject it unless the exact artifact association is established.",
                    require={"codes": ["unassociated-configuration"], "sameVersionLine": True},
                    inputs=(BASELINE, CONFIG))
def other_build(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    text = (work / "config.x86_64").read_text(encoding="utf-8")
    other = text.replace('="gcc (GCC) 16.2.1 20260810"', '="gcc (GCC) 16.2.0"')
    (work / "other.config").write_text(other, encoding="utf-8")
    refused = evidence.refusals(lambda: bound_configuration(baseline, other.encode()))
    return {"changed": other != text, "sameVersionLine": other.splitlines()[2] == text.splitlines()[2],
            "codes": [item["code"] for item in refused], "refused": refused}
