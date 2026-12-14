"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

# Cached rankings contain names of participants; they are recalculated on demand.
register("rankings.Ranking", delete=True)
register("rankings.RankingPage", delete=True)
register("rankings.RankingMessage", {"content": KEEP})
