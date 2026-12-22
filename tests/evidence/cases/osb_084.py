"""OSB-084: each patch states the options it needs, and an override may not contradict it."""
import evidence
from ferox_image.kernel import Override, read_options
from ferox_image.kernel_patches import decode_series, map_configuration

ticket = evidence.Ticket(
    "OSB-084", "Patch-to-config map",
    limits=("The patches and the configuration are made up. Only stated needs are compared; Kconfig does not run here, "
            "so an option that Kconfig itself would switch is not found.",))
INPUTS = tuple(f"tests/evidence/fixtures/kernel-patches/{name}" for name in ("series.json", "example.config"))


def configuration_map(work, value: str) -> dict:
    return map_configuration(decode_series((work / "series.json").read_bytes()),
                             read_options((work / "example.config").read_bytes()),
                             (Override("CONFIG_EXAMPLE_EARLY", value, "example-early", None),))


@ticket.reference("Compare a patch that needs a changed option with one that needs none.",
                  expected="Each entry states its effective configuration requirements.",
                  require={"example-timeout": "none",
                           "example-early": {"CONFIG_EXAMPLE_EARLY": {"needs": "y", "configuration": "n",
                                                                      "change": True}}}, inputs=INPUTS)
def stated_needs(work):
    return configuration_map(work, "y")


@ticket.contrasting("Declare an override that turns the needed option off.",
                    expected="Require reconciliation before selecting the series.",
                    require={"refused": [{"code": "contradictory-configuration",
                                          "path": "/patches/1/configuration/CONFIG_EXAMPLE_EARLY",
                                          "subject": "CONFIG_EXAMPLE_EARLY", "related": ["example-early"]}]},
                    inputs=INPUTS)
def contradictory_override(work):
    return {"refused": evidence.refusals(lambda: configuration_map(work, "n"))}
