"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

# Only paths in filetracker; files are not part of the database.
register("testrun.TestRunProgramSubmission", {"input_file": KEEP})
register("testrun.TestRunReport", {"comment": KEEP, "output_file": KEEP})
