"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import Const, Pseudonym, register

register(
    "pa.PARegistration",
    {
        "address": Pseudonym("Street {pk}", preserve_empty=True),
        "postal_code": Const("00-000", preserve_empty=True),
        "city": Const("City", preserve_empty=True),
        "job_name": Pseudonym("School {pk}"),
    },
)
