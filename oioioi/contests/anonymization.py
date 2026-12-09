"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

import json

from oioioi.base.anonymization import KEEP, TEXT, Const, Pseudonym, register

register(
    "contests.Contest",
    {
        "name": KEEP,
        "controller_name": KEEP,
        "contact_email": Pseudonym("contest{pk}@example.invalid", preserve_empty=True),
        "school_year": KEEP,
    },
)
register("contests.ContestAttachment", {"description": KEEP, "content": KEEP})
register("contests.Round", {"name": KEEP})
register("contests.ProblemInstance", {"short_name": KEEP})
# Comments written by admins about a submission.
register("contests.Submission", {"comment": TEXT})
register("contests.ScoreReport", {"comment": KEEP})
# The environ of a failed evaluation; keep the keys the report view expects.
register(
    "contests.FailureReport",
    {"message": KEEP, "json_environ": Const(json.dumps({"recipe": [], "error_handlers": []}))},
)
register("contests.ContestLink", {"description": KEEP, "url": KEEP})
register("contests.FilesMessage", {"content": KEEP})
register("contests.SubmissionsMessage", {"content": KEEP})
register("contests.SubmitMessage", {"content": KEEP})
register("contests.SubmissionMessage", {"content": KEEP})
