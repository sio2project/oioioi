"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

register("submitservice.SubmitServiceToken", delete=True)
