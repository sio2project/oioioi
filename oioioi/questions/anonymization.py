"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, Pseudonym, register

register("questions.Message", {"topic": Pseudonym("Topic {pk}"), "content": TEXT})
register("questions.ReplyTemplate", {"name": KEEP, "content": KEEP})
register("questions.NewsMessage", {"content": KEEP})
register("questions.AddQuestionMessage", {"content": KEEP})
