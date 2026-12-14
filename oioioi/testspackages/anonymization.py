"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("testspackages.TestsPackage", {"name": KEEP, "description": KEEP, "package": KEEP})
