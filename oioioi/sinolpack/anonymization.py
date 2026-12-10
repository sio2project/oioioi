"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register("sinolpack.ExtraConfig", {"config": KEEP})
register("sinolpack.ExtraFile", {"name": KEEP, "file": KEEP})
