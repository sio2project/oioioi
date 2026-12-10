"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("welcomepage.WelcomePageMessage", {"content": KEEP, "language": KEEP})
