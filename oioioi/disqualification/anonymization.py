"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, register

register("disqualification.Disqualification", {"title": TEXT, "content": TEXT})
register("disqualification.DisqualificationsConfig", {"info": KEEP})
