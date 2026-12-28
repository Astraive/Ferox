"""OSP-ADM-TRANSFER: what may leave the lab, and that everything else stays."""
import evidence
from ferox_image import admission
from ferox_image.documents import Refusal
from target_fixture import LIMIT, TABLE, table

ticket = evidence.Ticket("OSP-ADM-TRANSFER", "platform-adm-transfer", limits=(LIMIT,))


PUBLIC = {"targetClass": "laptop", "criterion": "LAPTOP/audio", "verdict": "Not run", "publicModel": "Example Laptop 1",
          "publicRevision": "board revision 1.2", "firmwareVersion": "7", "layout": "one host, one switch, one test drive"}


@ticket.reference("Export a made-up record that holds only public names and classes.",
                  expected="The record is given out as it is.", require={"exported": PUBLIC}, inputs=(TABLE,))
def public_record(work):
    return {"exported": admission.shareable(table(work), PUBLIC)}


@ticket.contrasting("Add a raw log, a list of installed programs, a serial number and a field that nobody listed. Then hide addresses, "
                    "home directories, a second line and a long list in public fields.",
                    expected="The whole record is refused, with each reason, and the refusal doesn't repeat the values.",
                    require={"fields": {"/rawLog": "not-shareable", "/userInventory": "not-shareable", "/serialNumber": "not-shareable",
                                        "/colour": "not-shareable"},
                             "values": {"/publicModel": "private-value", "/layout": "private-value", "/verdict": "private-value",
                                        "/targetClass": "private-value", "/firmwareVersion": "private-value", "/publicRevision": "private-value",
                                        "/criterion": "too-long"},
                             "repeated": []}, inputs=(TABLE,))
def private_record(work):
    known = table(work)
    secret = {"rawLog": "boot messages", "userInventory": "one program", "serialNumber": "SN-0001", "colour": "grey"}
    hidden = {"publicModel": "Example, 02:00:00:00:00:01", "layout": "files in /home/example", "verdict": "Pass\nand more",
              "targetClass": "laptop 2001:db8::1", "firmwareVersion": "7, 02-00-00-00-00-01", "publicRevision": "C:\\Users\\example",
              "criterion": "one more program, " * 20}

    def refused(record):
        return {item["path"]: item["code"] for item in evidence.refusals(lambda: admission.shareable(known, PUBLIC | record))}
    said = ""
    try:
        admission.shareable(known, PUBLIC | secret | hidden)
    except Refusal as refusal:
        said = str(refusal)
    return {"fields": refused(secret), "values": refused(hidden),
            "repeated": [value for value in (*secret.values(), *hidden.values()) if value in said]}
