"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("contestlogo.ContestLogo", {"image": KEEP, "link": KEEP})
register("contestlogo.ContestIcon", {"image": KEEP})
