"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, register

register("participants.Region", {"short_name": KEEP, "name": KEEP, "region_server": KEEP})
register("participants.TestRegistration", {"name": TEXT})
register("participants.TermsAcceptedPhrase", {"text": KEEP})
