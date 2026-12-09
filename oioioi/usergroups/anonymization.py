"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, Pseudonym, register

register("usergroups.UserGroup", {"name": Pseudonym("Group {pk}")})
register("usergroups.ActionConfig", {"key": KEEP})
