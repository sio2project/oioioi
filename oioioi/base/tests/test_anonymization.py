import datetime
from io import StringIO
from unittest import mock

from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from oioioi.base import anonymization
from oioioi.base.tests import TestCase
from oioioi.contests.models import Submission
from oioioi.ipdnsauth.models import IpToUser
from oioioi.oi.models import OIRegistration, School
from oioioi.questions.models import Message


def run(*args, **kwargs):
    out = StringIO()
    call_command("anonymize", *args, stdout=out, **kwargs)
    return out.getvalue()


class TestAnonymizationRules(TestCase):
    def test_every_personal_field_is_classified(self):
        # A new model field which may hold personal data needs a rule in the
        # app's anonymization.py: anonymize it, or mark it KEEP if it is safe.
        self.assertEqual(anonymization.unclassified_fields(), [])

    def test_rules_name_existing_fields(self):
        self.assertEqual(anonymization.invalid_rules(), [])

    def test_check_option(self):
        self.assertIn("All fields are classified", run("--check"))

    def test_list_rules(self):
        out = run("--list-rules")
        self.assertIn("auth.user.email: pseudonym", out)
        self.assertIn("sessions.session.*: delete rows", out)


class TestAnonymizeCommand(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_messages",
        "test_oi_registration",
    ]

    def test_refuses_without_setting(self):
        with self.assertRaisesMessage(CommandError, "ANONYMIZATION_ALLOWED"):
            run("--yes")
        self.assertTrue(User.objects.filter(username="test_user").exists())

    @override_settings(ANONYMIZATION_ALLOWED=True)
    def test_anonymize(self):
        user = User.objects.get(username="test_user")
        admin = User.objects.get(username="test_admin")
        # Clashes with the pseudonym of test_user, which must not break the
        # update of the unique username column.
        User.objects.filter(username="test_user2").update(username=f"user{user.pk}")
        Session.objects.create(session_key="x" * 32, session_data="data", expire_date=timezone.now() + datetime.timedelta(days=1))
        LogEntry.objects.create(
            user=admin,
            content_type=ContentType.objects.get_for_model(User),
            object_id=str(user.pk),
            object_repr="Test User",
            action_flag=ADDITION,
        )
        IpToUser.objects.create(user=user, ip_addr="192.0.2.1")
        Submission.objects.update(comment="")
        commented = Submission.objects.first()
        commented.comment = "Kowalski copied it"
        commented.save()

        out = run("--yes", "--keep-user", "test_admin")

        user.refresh_from_db()
        self.assertEqual(user.username, f"user{user.pk}")
        self.assertEqual(user.first_name, "User")
        self.assertEqual(user.last_name, str(user.pk))
        self.assertEqual(user.email, f"user{user.pk}@example.invalid")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(len(set(User.objects.exclude(username="test_admin").values_list("username", flat=True))), User.objects.count() - 1)

        self.assertIn("auth.user.username: pseudonym", out)

        admin.refresh_from_db()
        self.assertEqual(admin.username, "test_admin")
        self.assertEqual(admin.email, "test_admin@example.com")

        self.assertFalse(Session.objects.exists())
        self.assertFalse(LogEntry.objects.exists())
        self.assertFalse(IpToUser.objects.exists())

        reg = OIRegistration.objects.get()
        self.assertEqual(reg.address, f"Street {reg.pk}")
        self.assertEqual(reg.city, "City")
        self.assertEqual(reg.birthplace, "City")
        self.assertEqual(reg.postal_code, "00-000")
        self.assertEqual(reg.birthday, datetime.date(2000, 1, 1))
        self.assertEqual(reg.t_shirt_size, "L")
        school = School.objects.get()
        self.assertEqual(school.name, "XIV LO im. S.Staszica")
        self.assertEqual(school.email, f"school{school.pk}@example.invalid")

        for message in Message.objects.all():
            self.assertEqual(message.topic, f"Topic {message.pk}")
            self.assertEqual(message.content, f"Anonymized content #{message.pk}")

        commented.refresh_from_db()
        self.assertEqual(commented.comment, f"Anonymized comment #{commented.pk}")
        # Empty free-text fields stay empty.
        self.assertFalse(Submission.objects.exclude(pk=commented.pk).exclude(comment="").exists())

    @override_settings(ANONYMIZATION_ALLOWED=True)
    def test_refuses_with_unclassified_field(self):
        rule = anonymization._registry["oi.oiregistration"]
        fields = dict(rule.fields)
        del rule.fields["birthplace"]
        try:
            with self.assertRaisesMessage(CommandError, "oi.OIRegistration.birthplace"):
                run("--yes")
        finally:
            rule.fields = fields
        self.assertTrue(User.objects.filter(username="test_user").exists())

    @override_settings(ANONYMIZATION_ALLOWED=True)
    def test_confirmation(self):
        with mock.patch("builtins.input", return_value="wrong"), self.assertRaisesMessage(CommandError, "Aborted"):
            run()
        self.assertTrue(User.objects.filter(username="test_user").exists())
