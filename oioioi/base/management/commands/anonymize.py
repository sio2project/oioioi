from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections, transaction

from oioioi.base import anonymization


class Command(BaseCommand):
    help = (
        "Anonymizes personal data IN PLACE in the database this instance is configured to use. "
        "Meant for a restored copy of a production database (e.g. for a staging instance). "
        "Requires ANONYMIZATION_ALLOWED = True in settings. Files (filetracker) are not touched. "
        "Rules are defined in anonymization.py modules of the apps."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="Only check that every field which may hold personal data has a rule. Changes nothing.",
        )
        parser.add_argument(
            "--list-rules",
            action="store_true",
            help="Print the decision for every registered field and exit.",
        )
        parser.add_argument(
            "--keep-user",
            action="append",
            default=[],
            metavar="USERNAME",
            help="Leave this account in auth_user untouched (e.g. an admin who needs to log in). May be given many times.",
        )
        parser.add_argument(
            "--yes",
            action="store_true",
            help="Do not ask for confirmation.",
        )
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS, help="Database alias to anonymize.")

    def handle(self, *args, **options):
        if options["list_rules"]:
            for label, name, decision in anonymization.describe_rules():
                self.stdout.write(f"{label}.{name}: {decision}")
            return

        problems = anonymization.invalid_rules()
        missing = anonymization.unclassified_fields()
        if missing:
            problems.append("Fields which may hold personal data and have no anonymization rule:")
            problems.extend(f"  {name}" for name in missing)
        if problems:
            raise CommandError("\n".join(problems))
        if options["check"]:
            self.stdout.write("All fields are classified.")
            return

        if not getattr(settings, "ANONYMIZATION_ALLOWED", False):
            raise CommandError(
                "Refusing to anonymize: ANONYMIZATION_ALLOWED is not set. "
                "This command irreversibly rewrites the database; set ANONYMIZATION_ALLOWED = True "
                "only in settings of a copy which may be destroyed."
            )

        alias = options["database"]
        db = connections[alias].settings_dict
        where = f"{db.get('ENGINE')} database {db.get('NAME')!r} on host {db.get('HOST') or 'localhost'!r}"
        self.stdout.write(f"About to anonymize {where} (alias {alias!r}).")
        if options["keep_user"]:
            self.stdout.write(f"Accounts kept as they are: {', '.join(options['keep_user'])}")

        if not options["yes"]:
            answer = input(f"Type the database name ({db.get('NAME')}) to continue: ")
            if answer != str(db.get("NAME")):
                raise CommandError("Aborted.")

        ctx = anonymization.AnonymizationContext(keep_usernames=frozenset(options["keep_user"]))
        verbose = options["verbosity"] >= 1
        with transaction.atomic(using=alias):
            anonymization.anonymize(ctx, log=self.stdout.write if verbose else None, using=alias)
        self.stdout.write(self.style.SUCCESS("Anonymization finished."))
