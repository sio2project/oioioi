"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, TEXT, register

register("programs.Test", {"name": KEEP, "input_file": KEEP, "output_file": KEEP, "group": KEEP})
register("programs.LanguageOverrideForTest", {"language": KEEP})
register("programs.OutputChecker", {"exe_file": KEEP})
register("programs.LibraryProblemData", {"libname": KEEP})
register("programs.ModelSolution", {"name": KEEP, "source_file": KEEP})
# Only the path in filetracker; files are not part of the database.
register("programs.ProgramSubmission", {"source_file": KEEP, "user_language_code": KEEP})
# Compiler messages quote the submitted code.
register("programs.CompilationReport", {"compiler_output": TEXT})
register("programs.TestReport", {"comment": KEEP, "output_file": KEEP, "test_name": KEEP, "test_group": KEEP})
register("programs.GroupReport", {"group": KEEP, "dependency_prereqs": KEEP})
register("programs.ProblemCompiler", {"language": KEEP, "compiler": KEEP})
register("programs.ContestCompiler", {"language": KEEP, "compiler": KEEP})
register("programs.ProblemAllowedLanguage", {"language": KEEP})
