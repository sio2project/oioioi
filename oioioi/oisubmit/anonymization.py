"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

# Comma-separated suspicion reason codes.
register("oisubmit.OISubmitExtraData", {"comments": KEEP})
