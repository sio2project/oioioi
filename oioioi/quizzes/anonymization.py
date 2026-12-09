"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, register

register("quizzes.QuizQuestion", {"question": KEEP})
register("quizzes.QuizAnswer", {"answer": KEEP})
register("quizzes.QuizQuestionPicture", {"caption": KEEP, "file": KEEP})
register("quizzes.QuizAnswerPicture", {"caption": KEEP, "file": KEEP})
register("quizzes.QuizSubmissionTextAnswer", {"text_answer": TEXT})
register("quizzes.QuestionReport", {"comment": KEEP})
