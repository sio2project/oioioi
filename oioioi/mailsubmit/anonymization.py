"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("mailsubmit.MailSubmission", {"source_file": KEEP})
register("mailsubmit.MailSubmissionConfig", {"printout_text": KEEP})
