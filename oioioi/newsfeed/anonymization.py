"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("newsfeed.NewsLanguageVersion", {"language": KEEP, "title": KEEP, "content": KEEP})
