"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("interactive.Interactor", {"exe_file": KEEP})
