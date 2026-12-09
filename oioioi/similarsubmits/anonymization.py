"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import TEXT, register

register("similarsubmits.SubmissionsSimilarityGroup", {"comment": TEXT})
