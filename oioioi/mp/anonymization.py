"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, Const, Pseudonym, register

register(
    "mp.MP2025Registration",
    {
        "birth_year": Const(2000),
        "city": Const("City"),
        "teacher": Pseudonym("Teacher {pk}", preserve_empty=True),
    },
)
register("mp.MPUsesAIPhrase", {"prompt_text": KEEP, "no_ai_text": KEEP, "ai_text": KEEP})
register(
    "mp.MP2026Registration",
    {
        "birth_year": Const(2000),
        "city": Const("City"),
        "teacher": Pseudonym("Teacher {pk}", preserve_empty=True),
    },
)
