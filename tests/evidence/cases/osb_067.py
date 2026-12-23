"""OSB-067: the cache holds locked inputs by their content, and nothing that a build made."""
from dataclasses import replace

import evidence
from lab import FIXTURE, Lab
from ferox_image.acquire import Object, object_name, objects_of

ticket = evidence.Ticket("OSB-067", "Cache key fixtures",
                         limits=("The archive is made up. The classes are those of the input lock.",))
APP = "image:core/app"


@ticket.reference("Let two jobs with stores of their own bring in the same lock, one of them from another mirror path.",
                  expected="Both jobs point to the same reviewed object identity.",
                  require={"sameKeys": True, "sameBytes": True, "keyIsDigest": True, "classes": ["artifact", "index", "package", "signature"]},
                  inputs=(FIXTURE,))
def two_jobs(work):
    with Lab(work) as lab:
        stores = [lab.fill(name, lab.copy(f"mirror-{name}")) for name in ("one", "two")]
        objects = objects_of(lab.lock)
        app = next(item for item in objects if APP in item.users)
        return {"sameKeys": [store.path(item).name for item in objects for store in stores[:1]]
                == [store.path(item).name for item in objects for store in stores[1:]],
                "sameBytes": stores[0].path(app).read_bytes() == stores[1].path(app).read_bytes(),
                "keyIsDigest": object_name(app) == app.digest.partition(":")[2],
                "classes": sorted({item.kind for item in objects}),
                "keys": {item.users[0]: object_name(item) for item in objects if item.digest}}


@ticket.contrasting("Ask the store for a built root under the key of a locked package.",
                    expected="Refuse it as an ineligible object class.",
                    require={"refused": [{"code": "ineligible-class", "path": "/packages/3", "subject": APP, "related": []}]},
                    inputs=(FIXTURE,))
def built_root(work):
    with Lab(work) as lab:
        app = next(item for item in objects_of(lab.lock) if APP in item.users)
        root: Object = replace(app, kind="root", filename="root.tar")
        return {"refused": evidence.refusals(lambda: lab.store().path(root))}
