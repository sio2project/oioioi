"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

register(
    "problems.Problem",
    {"legacy_name": KEEP, "short_name": KEEP, "controller_name": KEEP, "package_backend_name": KEEP, "ascii_name": KEEP},
)
register("problems.ProblemName", {"name": KEEP})
register("problems.ProblemStatement", {"language": KEEP, "content": KEEP})
register("problems.ProblemAttachment", {"description": KEEP, "content": KEEP, "url": KEEP})
register(
    "problems.ProblemPackage",
    {"package_file": KEEP, "problem_name": KEEP, "celery_task_id": KEEP, "info": KEEP, "traceback": KEEP},
)
register("problems.ProblemSite", {"url_key": KEEP})
register("problems.OriginTag", {"name": KEEP})
register("problems.OriginTagLocalization", {"full_name": KEEP, "short_name": KEEP, "description": KEEP})
register("problems.OriginInfoCategory", {"name": KEEP})
register("problems.OriginInfoCategoryLocalization", {"full_name": KEEP})
register("problems.OriginInfoValue", {"value": KEEP})
register("problems.OriginInfoValueLocalization", {"full_value": KEEP})
register("problems.DifficultyTag", {"name": KEEP})
register("problems.DifficultyTagLocalization", {"full_name": KEEP})
register("problems.AlgorithmTag", {"name": KEEP})
register("problems.AlgorithmTagLocalization", {"full_name": KEEP})
