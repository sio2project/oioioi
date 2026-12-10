"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import Const, Pseudonym, register

register(
    "mp.MP2025Registration",
    {
        "birth_year": Const(2000),
        "city": Const("City"),
        "teacher": Pseudonym("Teacher {pk}", preserve_empty=True),
    },
)
