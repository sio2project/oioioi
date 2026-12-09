"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

import datetime

from oioioi.base.anonymization import KEEP, Const, Pseudonym, register

register("oi.SchoolType", {"name": KEEP})
# Schools are institutions from a public registry; only contact details,
# which may belong to a person, are replaced.
register(
    "oi.School",
    {
        "name": KEEP,
        "address": KEEP,
        "postal_code": KEEP,
        "city": KEEP,
        "phone": Const("000000000", preserve_empty=True),
        "email": Pseudonym("school{pk}@example.invalid", preserve_empty=True),
    },
)
register(
    "oi.OIRegistration",
    {
        "address": Pseudonym("Street {pk}"),
        "postal_code": Const("00-000"),
        "city": Const("City"),
        "phone": Const("000000000", preserve_empty=True),
        "birthday": Const(datetime.date(2000, 1, 1)),
        "birthplace": Const("City"),
    },
)
