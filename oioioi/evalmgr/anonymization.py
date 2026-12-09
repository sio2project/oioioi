"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

# Evaluation state of the source instance, useless in a copy.
register("evalmgr.QueuedJob", delete=True)
register("evalmgr.SavedEnviron", delete=True)
