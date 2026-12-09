"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("zeus.ZeusProblemData", {"zeus_id": KEEP})
register("zeus.ZeusTestReport", {"check_uid": KEEP})
