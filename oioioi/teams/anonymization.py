"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, Pseudonym, register

# The primary key of a team is its user, so the login stays equal to the
# user's (anonymized) username.
register("teams.Team", {"name": Pseudonym("Team {pk}"), "login": Pseudonym("user{pk}"), "join_key": KEEP})
