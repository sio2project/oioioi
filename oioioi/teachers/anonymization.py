"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, Pseudonym, register

register("teachers.Teacher", {"school": Pseudonym("School {pk}"), "join_date": KEEP})
# Random keys, not tied to a person.
register("teachers.RegistrationConfig", {"pupil_key": KEEP, "teacher_key": KEEP})
