"""OSB-167: the live user's home has a known owner and known content."""
import evidence
import live_fixture as live
from ferox_image.documents import parse_json
from ferox_image.live_session import check_home, decode

ticket = evidence.Ticket(
    "OSB-167", "Home template manifest",
    limits=("The inventory was read from /home/live of a built image. The build reads it again from each new root.",))
POLICY = "image/live-session.json"
HOME = "tests/evidence/fixtures/live-home.json"


@ticket.reference("Compare the home that the image's template made with the reviewed one.",
                  expected="All generated entries have the approved live user ownership.",
                  require={"owners": [[1000, 1000]], "entries": [".", ".bash_logout", ".bash_profile", ".bashrc"],
                           "problems": []}, inputs=(POLICY, HOME))
def neutral_template(work):
    policy, home = decode((work / "live-session.json").read_bytes()), parse_json((work / "live-home.json").read_bytes())
    return {"owners": sorted({(entry["uid"], entry["gid"]) for entry in home.values()}), "entries": sorted(home),
            "problems": live.found(check_home(policy, home))}


@ticket.contrasting("Add a builder's editor preference to the home, still owned by the builder.",
                    expected="Flag the unapproved personal file in the inventory.",
                    require={"problems": [
                        {"code": "unapproved-home-file", "at": "/home/live", "subject": ".nanorc", "related": []},
                        {"code": "wrong-owner", "at": "/home/live", "subject": ".nanorc", "related": []}]},
                    inputs=(POLICY, HOME))
def builder_preference(work):
    policy, home = decode((work / "live-session.json").read_bytes()), parse_json((work / "live-home.json").read_bytes())
    home[".nanorc"] = {"mode": "644", "uid": 1001, "gid": 1001, "sha256": "0" * 64}
    return {"problems": live.found(check_home(policy, home))}
