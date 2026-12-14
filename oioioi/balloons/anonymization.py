"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

register("balloons.BalloonsDisplay", delete=True)
register("balloons.BalloonsDeliveryAccessData", delete=True)
