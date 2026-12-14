"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

register("notifications.NotificationsSession", delete=True)
