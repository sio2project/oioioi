"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, Pseudonym, register

register("forum.Category", {"name": KEEP})
register("forum.Thread", {"name": Pseudonym("Thread {pk}")})
register("forum.Post", {"content": TEXT, "report_reason": TEXT})
register("forum.Ban", {"reason": TEXT})
register("forum.ForumMessage", {"content": KEEP})
register("forum.NewPostMessage", {"content": KEEP})
