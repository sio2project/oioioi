import functools
import importlib.metadata
import os
import re
import urllib
from collections import defaultdict
from datetime import UTC, datetime, timedelta  # pylint: disable=E0611
from types import SimpleNamespace
from unittest import mock

import pytest
import six
import yaml
from django.conf import settings
from django.contrib.admin.utils import quote
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.test import RequestFactory, SimpleTestCase
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone as django_timezone
from django.utils.html import escape, strip_tags
from django.utils.http import urlencode

from oioioi import default_settings
from oioioi.base.notification import NotificationHandler
from oioioi.base.preferences import ensure_preferences_exist_for_user
from oioioi.base.tests import (
    TestCase,
    check_is_accessible,
    check_not_accessible,
    fake_time,
    needs_linux,
)
from oioioi.base.utils.test_migrations import TestCaseMigrations
from oioioi.contests.handlers import send_notification_judged
from oioioi.contests.models import Contest, ContestPermission, ProblemInstance, Round, Submission
from oioioi.contests.scores import IntegerScore, ScoreValue
from oioioi.contests.tests import PrivateRegistrationController, SubmitMixin
from oioioi.evalmgr.tasks import create_environ
from oioioi.filetracker.tests import TestStreamingMixin
from oioioi.problems.models import Problem
from oioioi.programs import utils
from oioioi.programs.controllers import ProgrammingContestController
from oioioi.programs.handlers import collect_tests, delete_executable, make_report
from oioioi.programs.models import (
    CheckerFormatForContest,
    CheckerFormatForProblem,
    CompilationReport,
    LanguageOverrideForTest,
    ModelSolution,
    OutputChecker,
    ProblemAllowedLanguage,
    ProgramsConfig,
    ProgramSubmission,
    ReportActionsConfig,
    Test,
    TestReport,
    UserOutGenStatus,
    check_compilers_config,
)
from oioioi.programs.problem_instance_utils import get_allowed_languages_dict
from oioioi.programs.utils import form_field_id_for_langs, get_checker_format, sanitize_worker_text
from oioioi.programs.views import _testreports_to_generate_outs
from oioioi.sinolpack.models import ExtraConfig
from oioioi.sinolpack.tests import get_test_filename


def extract_code(show_response):
    open_pre_start = show_response.content.find(b"<pre") + len(b"<pre")
    open_pre_end = show_response.content.find(b">", open_pre_start) + 1
    close_pre_start = show_response.content.find(b"</pre>", open_pre_end)
    # Get substring and strip tags.
    show_response.content = strip_tags(six.ensure_text(show_response.content[open_pre_end:close_pre_start], errors="replace"))


def extract_code_from_diff(show_response):
    pre_first = show_response.content.find(b"</pre>") + len(b"</pre>")
    pre_start = show_response.content.find(b"<pre>", pre_first) + len(b"<pre>")
    pre_end = show_response.content.find(b"</pre>", pre_first)
    # Get substring and strip tags.
    show_response.content = strip_tags(six.ensure_text(show_response.content[pre_start:pre_end], errors="replace"))


class SubmitFileMixin(SubmitMixin):
    def submit_file(
        self,
        contest,
        problem_instance,
        file_size=1024,
        file_name="submission.cpp",
        kind="NORMAL",
        user=None,
    ):
        url = reverse("submit", kwargs={"contest_id": contest.id})

        file = ContentFile(b"a" * file_size, name=file_name)
        post_data = {"problem_instance_id": problem_instance.id, "file": file}

        if user:
            post_data.update({"kind": kind, "user": user})
        return self.client.post(url, post_data)

    def submit_code(
        self,
        contest,
        problem_instance,
        code="",
        prog_lang="C",
        send_file=False,
        kind="NORMAL",
        user=None,
    ):
        url = reverse("submit", kwargs={"contest_id": contest.id})
        file = ""
        if send_file:
            file = ContentFile("a" * 1024, name="a.c")
        langs_field_name = form_field_id_for_langs(problem_instance)

        post_data = {
            "problem_instance_id": problem_instance.id,
            "file": file,
            "code": code,
            langs_field_name: prog_lang,
        }
        if user:
            post_data.update({"kind": kind, "user": user})
        return self.client.post(url, post_data)


class TestProgrammingProblemController(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
    ]

    def test_safe_exec_mode(self):
        problem_instance = ProblemInstance.objects.get(pk=1)
        self.assertEqual(problem_instance.controller.get_safe_exec_mode(), "sio2jail")


class TestProgrammingContestController(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
    ]

    def test_safe_exec_mode(self):
        # CAUTION: 'sio2jail' is default value with an important reason.
        #          CHANGE ONLY IF YOU KNOW WHAT YOU ARE DOING.
        #          If you do so, don't forget to update another controllers
        #          which are using default value and have to use 'sio2jail' mode
        #          like OIContestController and TeacherContestController.
        contest = Contest.objects.get()
        self.assertEqual(contest.controller.get_safe_exec_mode(), "sio2jail")


class TestProblemInstanceExecutionMode(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
    ]

    def test_problem_instance_execution_mode_override(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)

        ProgramsConfig.objects.update_or_create(
            contest=contest,
            defaults={"execution_mode": "cpu"},
        )

        problem_instance.execution_mode = "sio2jail"
        problem_instance.save()
        self.assertEqual(problem_instance.controller.get_safe_exec_mode(), "sio2jail")

        problem_instance.execution_mode = "AUTO"
        problem_instance.save()
        self.assertEqual(problem_instance.controller.get_safe_exec_mode(), "cpu")

    def test_contestless_problem_instance_fallback(self):
        problem = Problem.objects.get()
        problem_instance = ProblemInstance.objects.create(
            problem=problem,
            short_name=f"detached{problem.id}",
        )
        self.assertEqual(
            problem_instance.controller.get_safe_exec_mode(),
            problem.controller.get_safe_exec_mode(),
        )

        problem_instance.execution_mode = "cpu"
        problem_instance.save()
        self.assertEqual(problem_instance.controller.get_safe_exec_mode(), "cpu")

    def test_problem_instance_default_execution_mode(self):
        problem = Problem.objects.get()
        contest_round = Round.objects.get()
        problem_instance = ProblemInstance.objects.create(
            round=contest_round,
            problem=problem,
            short_name=f"autoexec{contest_round.id}",
        )
        self.assertEqual(problem_instance.execution_mode, "AUTO")


class TestProgrammingExecModeUnsafe(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
        "test_submission",
    ]

    @override_settings(USE_UNSAFE_EXEC=True)
    def test_unsafe_exec_overrides_problem_instance(self):
        submission = Submission.objects.get(pk=1)
        submission.problem_instance.execution_mode = "cpu"
        submission.problem_instance.save()

        environ = {"extra_args": []}
        submission.problem_instance.problem.controller.generate_base_environ(environ, submission)
        self.assertEqual(environ["exec_mode"], "unsafe")


class TestProgramsViews(TestCase, TestStreamingMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
        "test_submission",
    ]

    def _get_source_page(self, file_name=None):
        self.assertTrue(self.client.login(username="test_user"))
        submission = ProgramSubmission.objects.get(pk=1)
        if file_name is not None:
            submission.source_file.save(file_name, ContentFile(b"print(1)\n"))
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        response = self.client.get(reverse("show_submission_source", kwargs=kwargs))
        self.assertEqual(response.status_code, 200)
        return response

    def test_format_button_shown_for_cpp(self):
        response = self._get_source_page()
        self.assertContains(response, 'id="format_btn"')
        self.assertContains(response, 'data-language="cpp"')
        self.assertContains(response, "code_formatter.bundle.js")

    def test_format_button_language_for_c(self):
        response = self._get_source_page("file.c")
        self.assertContains(response, 'data-language="c"')

    def test_format_button_hidden_for_python(self):
        response = self._get_source_page("file.py")
        self.assertNotContains(response, 'id="format_btn"')
        self.assertNotContains(response, "code_formatter.bundle.js")

    def test_submission_views(self):
        self.assertTrue(self.client.login(username="test_user"))
        submission = ProgramSubmission.objects.get(pk=1)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        # Download shown response.
        show_response = self.client.get(reverse("show_submission_source", kwargs=kwargs))
        self.assertEqual(show_response.status_code, 200)
        # Download plain text response.
        download_response = self.client.get(reverse("download_submission_source", kwargs=kwargs))
        # Extract code from <pre>'s
        extract_code(show_response)
        # Shown code has entities like &gt; - let's escape the plaintext.
        download_response_content = escape(self.streamingContent(download_response).decode("utf-8"))
        # Now it should work.
        self.assertEqual(download_response.status_code, 200)
        self.assertTrue(download_response.streaming)
        self.assertEqual(show_response.content.decode("utf-8"), download_response_content)
        self.assertIn("main()", show_response.content.decode("utf-8"))
        self.assertTrue(show_response.content.strip().endswith(b"}"))
        self.assertTrue(download_response["Content-Disposition"].startswith("attachment"))

    def test_test_views(self):
        self.assertTrue(self.client.login(username="test_admin"))
        self.client.get("/c/c/")  # 'c' becomes the current contest

        test = Test.objects.get(name="0")
        kwargs = {"test_id": test.id}
        response = self.client.get(reverse("download_input_file", kwargs=kwargs))
        self.assertStreamingEqual(response, b"1 2\n")
        response = self.client.get(reverse("download_output_file", kwargs=kwargs))
        self.assertStreamingEqual(response, b"3\n")

    def test_submissions_permissions(self):
        submission = Submission.objects.get(pk=1)
        test = Test.objects.get(name="0")
        for view in ["show_submission_source", "download_submission_source"]:
            check_not_accessible(
                self,
                view,
                kwargs={
                    "contest_id": submission.problem_instance.contest.id,
                    "submission_id": submission.id,
                },
            )
        check_not_accessible(
            self,
            "source_diff",
            kwargs={
                "contest_id": submission.problem_instance.contest.id,
                "submission1_id": submission.id,
                "submission2_id": submission.id,
            },
        )
        for view in ["download_input_file", "download_output_file"]:
            check_not_accessible(self, view, kwargs={"test_id": test.id})
        self.assertTrue(self.client.login(username="test_user"))
        for view in ["download_input_file", "download_output_file"]:
            check_not_accessible(self, view, kwargs={"test_id": test.id})
        self.assertTrue(self.client.login(username="test_contest_admin"))
        for view in ["download_input_file", "download_output_file"]:
            url = reverse(view, kwargs={"test_id": test.id})
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)

    def test_checker_exe_download(self):
        checker = OutputChecker.objects.get(problem__pk=1)
        kwargs = {"contest_id": "c", "checker_id": checker.id}
        check_not_accessible(self, "download_checker_file", kwargs=kwargs)
        for username in ["test_user", "test_observer"]:
            self.assertTrue(self.client.login(username=username))
            check_not_accessible(self, "download_checker_file", kwargs=kwargs)

        # Same rule as for tests: admins of a contest that uses the problem.
        for username in ["test_contest_basicadmin", "test_contest_admin"]:
            self.assertTrue(self.client.login(username=username))
            response = self.client.get(reverse("download_checker_file", kwargs=kwargs))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(self.streamingContent(response).startswith(b"#!/bin/bash"))

        # The problem is not used in this contest, so its admins can't download the checker.
        other = Contest.objects.create(id="other", name="Other", controller_name=Contest.objects.get().controller_name)
        ContestPermission.objects.create(user=User.objects.get(username="test_contest_admin"), contest=other, permission="contests.contest_admin")
        check_not_accessible(self, "download_checker_file", kwargs={"contest_id": other.id, "checker_id": checker.id})

        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(reverse("download_checker_file", kwargs={"checker_id": checker.id}))
        self.assertEqual(response.status_code, 200)

    @needs_linux
    def test_model_solutions_view(self):
        pi = ProblemInstance.objects.get()
        ModelSolution.objects.recreate_model_submissions(pi)

        self.client.get("/c/c/")  # 'c' becomes the current contest
        url = reverse("model_solutions", args=(pi.id,))

        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(url)

        no_whitespaces_content = re.sub(r"\s*", "", response.content.decode("utf-8"))
        for element in [">sum<", ">sumb0<", ">sums1<", ">100<", ">0<"]:
            self.assertIn(element, no_whitespaces_content)

        self.assertNotContains(response, "submission--INI_OK")
        self.assertContains(response, "submission--INI_ERR", count=1)
        self.assertContains(response, "submission--OK25", count=8)
        self.assertContains(response, "submission--WA", count=5)
        self.assertContains(response, "submission--CE", count=1)

        self.assertNotContains(response, "submission--WA25")
        self.assertNotContains(response, "submission--WA50")
        self.assertNotContains(response, "submission-- ")
        self.assertNotContains(response, "submission-- ")

        self.assertEqual(no_whitespaces_content.count(">10.00s<"), 5)


class TestSourceWithoutContest(TestCase):
    fixtures = [
        "test_users",
        "test_problem_instance_without_contest",
        "test_submission_source",
        "test_full_package",
    ]

    # Regressive test for SIO-2211.
    def test_source_permissions(self):
        submission = Submission.objects.get(pk=1)

        self.assertTrue(self.client.login(username="test_user"))
        check_is_accessible(self, "show_submission_source", kwargs={"submission_id": submission.id})

        self.assertTrue(self.client.login(username="test_admin"))
        check_is_accessible(self, "show_submission_source", kwargs={"submission_id": submission.id})

        self.assertTrue(self.client.login(username="test_user2"))
        check_not_accessible(self, "show_submission_source", kwargs={"submission_id": submission.id})


class TestHeaderLinks(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def test_link_to_changelist_visibility(self):
        submission = Submission.objects.get(pk=1)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }

        # First check if admin can see the link.
        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(reverse("submission", kwargs=kwargs))
        link_url = reverse("oioioiadmin:contests_submission_changelist")
        link_url += "?" + urlencode({"pi": submission.problem_instance.problem.name})
        self.assertContains(
            response,
            f'<a href="{link_url}">{submission.problem_instance}</a>',
            html=True,
        )

        # And if normal user can't see it. Check just for href.
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertNotContains(response, f'<a href="{link_url}">', html=True)


class TestProgramsXssViews(TestCase, TestStreamingMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission_xss",
    ]

    def test_submission_xss_views(self):
        self.assertTrue(self.client.login(username="test_user"))
        submission = Submission.objects.get(pk=1)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        # Download shown response.
        show_response = self.client.get(reverse("show_submission_source", kwargs=kwargs))
        # Download plain text response.
        download_response = self.client.get(reverse("download_submission_source", kwargs=kwargs))
        # Get code from diff view
        diff_response = self.client.get(
            reverse(
                "source_diff",
                kwargs={
                    "contest_id": submission.problem_instance.contest.id,
                    "submission1_id": submission.id,
                    "submission2_id": submission.id,
                },
            )
        )
        # Response status before extract_code
        self.assertEqual(show_response.status_code, 200)
        self.assertEqual(diff_response.status_code, 200)
        # Extract code from <pre>'s
        extract_code(show_response)
        extract_code_from_diff(diff_response)
        # Shown code has entities like &gt; - let's escape the plaintext.
        download_response_content = escape(self.streamingContent(download_response).decode("utf-8"))
        # Now it should work.
        self.assertEqual(download_response.status_code, 200)
        self.assertTrue(download_response.streaming)
        self.assertEqual(show_response.content.decode("utf-8"), download_response_content)
        self.assertNotContains(show_response, "<script>")
        self.assertNotContains(diff_response, "<script>")
        self.assertNotIn(download_response_content, "<script>")
        self.assertContains(show_response, "main()")
        self.assertContains(diff_response, "main()")
        self.assertTrue(show_response.content.strip().endswith(b"}"))
        self.assertTrue(diff_response.content.strip().endswith(b"}"))
        self.assertTrue(download_response["Content-Disposition"].startswith("attachment"))


class TestOtherSubmissions(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_submissions_CE",
    ]

    def _test_get(self, username):
        self.assertTrue(self.client.login(username=username))
        submission = Submission.objects.get(pk=1)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Other submissions for this problem")
        self.assertContains(response, "submission--OK")
        self.assertContains(response, "submission--CE")

    def test_admin(self):
        self._test_get("test_admin")

    def test_user(self):
        self._test_get("test_user")


class TestNoOtherSubmissions(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def _test_get(self, username):
        self.assertTrue(self.client.login(username=username))
        submission = Submission.objects.get(pk=1)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Other submissions for this problem")
        self.assertContains(response, "submission--OK")

    def test_admin(self):
        self._test_get("test_admin")

    def test_user(self):
        self._test_get("test_user")


class TestDiffView(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_another_submission",
    ]

    def test_saving_button(self):
        self.assertTrue(self.client.login(username="test_admin"))
        submission = Submission.objects.get(pk=1)
        submission2 = Submission.objects.get(pk=2)
        kwargs = {
            "contest_id": submission.problem_instance.contest.id,
            "submission_id": submission.id,
        }
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertContains(response, 'id="diff-button-save"')
        response = self.client.get(reverse("save_diff_id", kwargs=kwargs))
        self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertContains(response, 'id="diff-button-do"')
        kwargs2 = {
            "contest_id": submission.problem_instance.contest.id,
            "submission1_id": submission2.id,
            "submission2_id": submission.id,
        }
        self.assertContains(response, reverse("source_diff", kwargs=kwargs2))
        response = self.client.get(reverse("source_diff", kwargs=kwargs2))
        self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("submission", kwargs=kwargs))
        self.assertContains(response, 'id="diff-button-save"')

    def test_diff_view(self):
        self.assertTrue(self.client.login(username="test_admin"))
        submission1 = Submission.objects.get(pk=1)
        submission2 = Submission.objects.get(pk=2)
        kwargs = {
            "contest_id": submission1.problem_instance.contest.id,
            "submission1_id": submission1.id,
            "submission2_id": submission2.id,
        }
        kwargsrev = {
            "contest_id": submission1.problem_instance.contest.id,
            "submission1_id": submission2.id,
            "submission2_id": submission1.id,
        }
        response = self.client.get(reverse("source_diff", kwargs=kwargs))
        self.assertContains(response, reverse("source_diff", kwargs=kwargsrev))
        self.assertContains(response, "diff-highlight diff-highlight__line left")
        self.assertContains(response, "diff-highlight diff-highlight__line right")
        self.assertContains(response, "diff-highlight diff-highlight__num left")
        self.assertContains(response, "diff-highlight diff-highlight__num right")


class TestSubmission(TestCase, SubmitFileMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_extra_problem",
    ]

    def setUp(self):
        self.assertTrue(self.client.login(username="test_user"))

    @override_settings(TIME_ZONE="Europe/Warsaw")
    def test_submission_completed_notification(self):
        msg_count = defaultdict(int)
        messages = []

        @classmethod
        def fake_send_notification(
            cls,
            user,
            notification_type,
            notification_message,
            notificaion_message_arguments,
        ):
            if user.pk == 1002:
                msg_count["user_1002_notifications"] += 1
            if user.pk == 1001:
                msg_count["user_1001_notifications"] += 1
            messages.append((notification_message, notificaion_message_arguments))

        send_notification_backup = NotificationHandler.send_notification
        NotificationHandler.send_notification = fake_send_notification

        submission = Submission.objects.get(pk=1)

        environ = create_environ()
        environ["extra_args"] = {}
        environ["is_rejudge"] = False
        environ["submission_id"] = submission.pk
        environ["contest_id"] = submission.problem_instance.contest.id
        send_notification_judged(environ)

        # Check if a notification for user 1001 was send
        # And user 1002 doesn't received a notification
        self.assertEqual(len(messages), 1)
        self.assertEqual(msg_count["user_1001_notifications"], 1)
        self.assertEqual(msg_count["user_1002_notifications"], 0)

        environ["is_rejudge"] = True
        send_notification_judged(environ)
        self.assertEqual(len(messages), 1)

        environ["is_rejudge"] = False
        # Results barely not available, should catch timezone-related errors
        Round.objects.update(results_date=django_timezone.now() + timedelta(minutes=30))
        send_notification_judged(environ)
        self.assertEqual(len(messages), 1)

        Round.objects.update(results_date=None)
        send_notification_judged(environ)
        self.assertEqual(len(messages), 1)

        self.assertIn("%(score)s", messages[0][0])
        self.assertIn("score", messages[0][1])
        self.assertEqual(messages[0][1]["score"], "34")
        self.assertIn("was judged", messages[0][0])
        self.assertNotIn("Initial result", messages[0][0])

        NotificationHandler.send_notification = send_notification_backup

    @override_settings(WARN_ABOUT_REPEATED_SUBMISSION=True)
    def test_repeated_submission_fail(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_file(contest, problem_instance)
        response = self.submit_file(contest, problem_instance)
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Please resubmit")

    @override_settings(WARN_ABOUT_REPEATED_SUBMISSION=True)
    def test_repeated_submission_different_problems(self):
        contest = Contest.objects.get()
        problem_instance1 = ProblemInstance.objects.get(pk=1)
        problem_instance2 = ProblemInstance.objects.get(pk=2)
        response = self.submit_file(contest, problem_instance1)
        response = self.submit_file(contest, problem_instance2)
        self._assertSubmitted(contest, response)

    @override_settings(WARN_ABOUT_REPEATED_SUBMISSION=True)
    def test_repeated_submission_success(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_file(contest, problem_instance)
        response = self.submit_file(contest, problem_instance)
        response = self.submit_file(contest, problem_instance)
        self._assertSubmitted(contest, response)

    def test_simple_submission(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        round = Round.objects.get()
        round.start_date = datetime(2012, 7, 31, tzinfo=UTC)
        round.end_date = datetime(2012, 8, 10, tzinfo=UTC)
        round.save()

        with fake_time(datetime(2012, 7, 10, tzinfo=UTC)):
            response = self.submit_file(contest, problem_instance)
            self.assertEqual(200, response.status_code)
            self.assertContains(response, "Sorry, there are no problems")

        with fake_time(datetime(2012, 7, 31, tzinfo=UTC)):
            response = self.submit_file(contest, problem_instance)
            self._assertSubmitted(contest, response)

        with fake_time(datetime(2012, 8, 5, tzinfo=UTC)):
            response = self.submit_file(contest, problem_instance)
            self._assertSubmitted(contest, response)

        with fake_time(datetime(2012, 8, 10, tzinfo=UTC)):
            response = self.submit_file(contest, problem_instance)
            self._assertSubmitted(contest, response)

        with fake_time(datetime(2012, 8, 11, tzinfo=UTC)):
            response = self.submit_file(contest, problem_instance)
            self.assertEqual(200, response.status_code)
            self.assertContains(response, "Sorry, there are no problems")

    def _set_code_size_limit(self, limit):
        ec = ExtraConfig.objects.get()
        conf = ec.parsed_config
        conf["submission_size_limit"] = limit
        ec.config = yaml.dump(conf)
        ec.save()

    def test_huge_submission(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_file(contest, problem_instance, file_size=102405)
        self.assertContains(response, "File size limit exceeded.")
        self.assertNotContains(response, "You have to either choose file or paste")
        self._set_code_size_limit(102404)
        response = self.submit_file(contest, problem_instance, file_size=102405)
        self.assertContains(response, "File size limit exceeded.")
        self._set_code_size_limit(102405)
        response = self.submit_file(contest, problem_instance, file_size=102405)
        self.assertEqual(response.status_code, 302)

    def test_huge_code_length(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        code = "a" * 102401
        response = self.submit_code(contest, problem_instance, code=code)
        self.assertContains(response, "Code length limit exceeded.")
        self._set_code_size_limit(102400)
        response = self.submit_code(contest, problem_instance, code=code)
        self.assertContains(response, "Code length limit exceeded.")
        self._set_code_size_limit(102401)
        response = self.submit_code(contest, problem_instance, code=code)
        self.assertEqual(response.status_code, 302)

    def test_size_limit_accuracy(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_file(contest, problem_instance, file_size=102400)
        self._assertSubmitted(contest, response)

    def test_submissions_limitation(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        problem_instance.submissions_limit = 2
        problem_instance.save()
        response = self.submit_file(contest, problem_instance)
        self._assertSubmitted(contest, response)
        response = self.submit_file(contest, problem_instance)
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Submission limit for the problem")

    def _assertUnsupportedExtension(self, contest, problem_instance, name, ext):
        response = self.submit_file(contest, problem_instance, file_name=f"{name}.{ext}")
        self.assertContains(response, "Unknown or not supported file extension.")

    def test_extension_checking(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        self._assertUnsupportedExtension(contest, problem_instance, "xxx", "")
        self._assertUnsupportedExtension(contest, problem_instance, "xxx", "e")
        self._assertUnsupportedExtension(contest, problem_instance, "xxx", "cppp")
        response = self.submit_file(contest, problem_instance, file_name="a.tar.cpp")
        self._assertSubmitted(contest, response)

    def test_code_pasting(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_code(contest, problem_instance, "some code")
        self._assertSubmitted(contest, response)
        response = self.submit_code(contest, problem_instance, "some code", "")
        self.assertContains(response, "You have to choose programming language.")
        response = self.submit_code(contest, problem_instance, "")
        self.assertContains(response, "You have to either choose file or paste code.")
        response = self.submit_code(contest, problem_instance, "some code", send_file=True)
        self.assertContains(response, "You have to either choose file or paste code.")

    def test_preferred_programming_language_is_selected(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        user = User.objects.get(username="test_user")
        ensure_preferences_exist_for_user(user)
        user.userpreferences.programming_language = "C++"
        user.userpreferences.save()

        response = self.client.get(reverse("submit", kwargs={"contest_id": contest.id}))
        field = response.context["form"].fields[form_field_id_for_langs(problem_instance)]
        self.assertEqual(field.initial, "C++")

    def test_dropped_file_overrides_preferred_programming_language(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        user = User.objects.get(username="test_user")
        ensure_preferences_exist_for_user(user)
        user.userpreferences.programming_language = "C++"
        user.userpreferences.save()

        url = reverse("submit", kwargs={"contest_id": contest.id})
        field_name = form_field_id_for_langs(problem_instance)
        for file_name, expected_language in [("sum.c", "C"), ("sum.xyz", "C++")]:
            response = self.client.post(url, {"dropped_solution": "some code", "dropped_solution_name": file_name})
            self.assertEqual(response.context["form"].fields[field_name].initial, expected_language)

    def test_uploaded_file_overrides_chosen_programming_language(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        url = reverse("submit", kwargs={"contest_id": contest.id})
        file = ContentFile(b"a" * 1024, name="submission.cpp")
        response = self.client.post(
            url,
            {"problem_instance_id": problem_instance.id, "file": file, form_field_id_for_langs(problem_instance): "C"},
        )
        self._assertSubmitted(contest, response)
        submission = ProgramSubmission.objects.latest("pk")
        self.assertTrue(submission.source_file.name.endswith(".cpp"))

    @override_settings(WARN_ABOUT_REPEATED_SUBMISSION=True)
    def test_pasting_unicode_code(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        response = self.submit_code(contest, problem_instance, chr(12345), user="test_user")
        self._assertSubmitted(contest, response)

    def test_limiting_extensions(self):
        contest = Contest.objects.get()
        problem_instance = ProblemInstance.objects.get(pk=1)
        self._assertUnsupportedExtension(contest, problem_instance, "xxx", "inv4l1d_3xt")
        response = self.submit_file(contest, problem_instance, file_name="a.c")
        self._assertSubmitted(contest, response)


class TestSubmissionAdmin(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def test_submissions_changelist(self):
        self.assertTrue(self.client.login(username="test_admin"))
        pi = ProblemInstance.objects.get()
        ModelSolution.objects.recreate_model_submissions(pi)

        self.client.get("/c/c/")  # 'c' becomes the current contest
        url = reverse("oioioiadmin:contests_submission_changelist")

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "(sum.c)")
        self.assertContains(response, "test_user")
        self.assertContains(response, "submission--OK")
        self.assertContains(response, "submission_diff_action")


class TestSubmittingAsAdmin(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_problem_instance",
        "test_full_package",
    ]

    def test_ignored_submission(self):
        self.assertTrue(self.client.login(username="test_user"))
        contest = Contest.objects.get()
        pi = ProblemInstance.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "IGNORED")

        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "IGNORED")

        data = {
            "problem_instance_id": pi.id,
            "file": open(get_test_filename("sum-various-results.cpp"), "rb"),
            "user": "test_user",
            "kind": "IGNORED",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Submission.objects.count(), 1)
        submission = Submission.objects.get()
        self.assertEqual(submission.user.username, "test_user")
        self.assertEqual(submission.kind, "IGNORED")

        url = reverse("default_ranking", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Test User")

        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("my_submissions", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ignored")

    def test_submitting_as_self(self):
        self.assertTrue(self.client.login(username="test_admin"))
        contest = Contest.objects.get()
        pi = ProblemInstance.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})

        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "IGNORED")
        self.assertContains(response, "NORMAL")

        f = open(get_test_filename("sum-various-results.cpp"), "rb")
        data = {
            "problem_instance_id": pi.id,
            "file": f,
            "user": "test_admin",
            "kind": "NORMAL",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Submission.objects.count(), 1)
        submission = Submission.objects.get()
        self.assertEqual(submission.user.username, "test_admin")
        self.assertEqual(submission.kind, "NORMAL")

        ps = ProgramSubmission.objects.get()
        f.seek(0, os.SEEK_END)
        self.assertEqual(ps.source_length, f.tell())

        url = reverse("default_ranking", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Test Admin")
        self.assertContains(response, "no one in this ranking")


class PrivateProgrammingContestController(ProgrammingContestController):
    def registration_controller(self):
        return PrivateRegistrationController(self.contest)


class TestSubmittingAsContestAdmin(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
    ]

    def test_missing_permission(self):
        contest = Contest.objects.get()
        contest.controller_name = "oioioi.programs.tests.PrivateProgrammingContestController"
        contest.save()
        pi = ProblemInstance.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})

        self.assertTrue(self.client.login(username="test_contest_admin"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "IGNORED")

        data = {
            "problem_instance_id": pi.id,
            "file": open(get_test_filename("sum-various-results.cpp"), "rb"),
            "user": "test_user",
            "kind": "NORMAL",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Submission.objects.count(), 0)
        self.assertContains(response, "enough privileges")


class TestSubmittingAsObserver(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
    ]

    def test_ignored_submission(self):
        self.assertTrue(self.client.login(username="test_observer"))
        contest = Contest.objects.get()
        pi = ProblemInstance.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "IGNORED")

        data = {
            "problem_instance_id": pi.id,
            "file": open(get_test_filename("sum-various-results.cpp"), "rb"),
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Submission.objects.count(), 1)
        submission = Submission.objects.get()
        self.assertEqual(submission.user.username, "test_observer")
        self.assertEqual(submission.kind, "IGNORED")

        url = reverse("default_ranking", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Test Observer")

        url = reverse("my_submissions", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ignored")


class TestNotifications(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
        "test_submission",
    ]

    def test_initial_results_notification(self):
        msg_count = defaultdict(int)
        messages = []

        @classmethod
        def fake_send_notification(
            cls,
            user,
            notification_type,
            notification_message,
            notificaion_message_arguments,
        ):
            if user.pk == 1001 and notification_type == "initial_results":
                msg_count["user_1001_notifications"] += 1
            messages.append((notification_message, notificaion_message_arguments))

        send_notification_backup = NotificationHandler.send_notification
        NotificationHandler.send_notification = fake_send_notification
        environ = {
            "compilation_result": "OK",
            "submission_id": 1,
            "status": "OK",
            "score": None,
            "max_score": None,
            "compilation_message": "",
            "tests": {},
            "is_rejudge": False,
        }

        send_notification_judged(environ, "INITIAL")
        # Check if a notification for user 1001 was sent
        self.assertEqual(msg_count["user_1001_notifications"], 1)

        environ["status"] = "CE"
        send_notification_judged(environ, "INITIAL")
        # We should send a notif even for non-compiling submissions
        self.assertEqual(msg_count["user_1001_notifications"], 2)

        environ["is_rejudge"] = True
        send_notification_judged(environ, "INITIAL")
        # No notification should be sent for a rejudge
        self.assertEqual(msg_count["user_1001_notifications"], 2)

        self.assertIn("Initial result", messages[0][0])
        self.assertNotIn("was judged", messages[0][0])

        NotificationHandler.send_notification = send_notification_backup


class TestSanitizeWorkerText(SimpleTestCase):
    def test_nul_and_surrogates(self):
        self.assertEqual(sanitize_worker_text("a\x00b\udcffc"), "a\ufffdb\ufffdc")
        self.assertEqual(sanitize_worker_text("Zła odpowiedź"), "Zła odpowiedź")

    def test_truncation(self):
        self.assertEqual(sanitize_worker_text("x" * 10, 10), "x" * 10)
        self.assertEqual(sanitize_worker_text("x" * 11, 10), "x" * 9 + "…")
        self.assertEqual(sanitize_worker_text("x" * 1000), "x" * 1000)


class TestMakeReportSanitizesWorkerText(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def _make_env(self, compilation_result, compilation_message):
        return {
            "submission_id": Submission.objects.get().id,
            "status": "WA",
            "score": None,
            "max_score": None,
            "compilation_result": compilation_result,
            "compilation_message": compilation_message,
            "tests": {"1a": {"group": "1"}},
            "test_results": {
                "1a": {
                    "exec_time_limit": 1000,
                    "exec_mem_limit": 65536,
                    "max_score": None,
                    "score": None,
                    "status": "WA",
                    "time_used": 1,
                    "mem_used": 1,
                    "result_string": "bad\x00output\udcff",
                },
            },
        }

    def test_checker_comment(self):
        env = make_report(self._make_env("OK", ""))
        report = TestReport.objects.get(submission_report_id=env["report_id"])
        self.assertEqual(report.comment, "bad\ufffdoutput\ufffd")

    def test_compiler_output(self):
        env = make_report(self._make_env("CE", "a.cpp:1:1: error: 'x\x00y'"))
        report = CompilationReport.objects.get(submission_report_id=env["report_id"])
        self.assertEqual(report.compiler_output, "a.cpp:1:1: error: 'x\ufffdy'")


class TestScorers(TestCase):
    t_results_ok = (
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 0},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 50},
        ),
        (
            {"exec_time_limit": 1000, "max_score": 100},
            {"result_code": "OK", "time_used": 501},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 75},
        ),
        (
            {"exec_time_limit": 1000, "max_score": 100},
            {"result_code": "OK", "time_used": 999},
        ),
        ({"max_score": 100}, {"result_code": "OK", "time_used": 0}),
        ({"max_score": 100}, {"result_code": "OK", "time_used": 99999}),
    )

    t_results_ok_perc = (
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 0, "result_percentage": (99, 1)},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 75, "result_percentage": (50, 1)},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 75, "result_percentage": (0, 1)},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 99, "result_percentage": (1, 1)},
        ),
    )

    t_results_unequal_max_scores = (
        (
            {"exec_time_limit": 100, "max_score": 10},
            {"result_code": "OK", "time_used": 10},
        ),
        (
            {"exec_time_limit": 1000, "max_score": 20},
            {"result_code": "WA", "time_used": 50},
        ),
    )

    t_expected_unequal_max_scores = [
        (IntegerScore(10), IntegerScore(10), "OK"),
        (IntegerScore(0), IntegerScore(20), "WA"),
    ]

    t_results_wrong = [
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "WA", "time_used": 75},
        ),
        (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "RV", "time_used": 75},
        ),
    ]

    t_expected_wrong = [
        (IntegerScore(0), IntegerScore(100), "WA"),
        (IntegerScore(0), IntegerScore(100), "RV"),
    ]

    def test_discrete_test_scorer(self):
        exp_scores = [100] * len(self.t_results_ok)
        exp_max_scores = [100] * len(self.t_results_ok)
        exp_statuses = ["OK"] * len(self.t_results_ok)
        expected = list(zip(exp_scores, exp_max_scores, exp_statuses, strict=False))

        results = list(map(utils.discrete_test_scorer, *list(zip(*self.t_results_ok, strict=False))))
        self.assertEqual(expected, results)

        results = list(map(utils.discrete_test_scorer, *list(zip(*self.t_results_wrong, strict=False))))
        self.assertEqual(self.t_expected_wrong, results)

        results = list(map(utils.discrete_test_scorer, *list(zip(*self.t_results_unequal_max_scores, strict=False))))
        self.assertEqual(self.t_expected_unequal_max_scores, results)

    def test_threshold_linear_test_scorer(self):
        exp_scores = [100, 100, 99, 50, 1, 100, 100]
        exp_max_scores = [100] * len(self.t_results_ok)
        exp_statuses = ["OK"] * len(self.t_results_ok)
        expected = list(zip(exp_scores, exp_max_scores, exp_statuses, strict=False))

        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_ok, strict=False))))
        self.assertEqual(expected, results)

        exp_scores = [99, 25, 0, 1]
        exp_max_scores = [100] * len(self.t_results_ok_perc)
        exp_statuses = ["OK"] * len(self.t_results_ok_perc)
        expected = list(zip(exp_scores, exp_max_scores, exp_statuses, strict=False))

        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_ok_perc, strict=False))))
        self.assertEqual(expected, results)

        malformed = (
            {"exec_time_limit": 100, "max_score": 100},
            {"result_code": "OK", "time_used": 101},
        )
        self.assertEqual(utils.threshold_linear_test_scorer(*malformed), (0, 100, "TLE"))

        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_wrong, strict=False))))
        self.assertEqual(self.t_expected_wrong, results)

        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_unequal_max_scores, strict=False))))
        self.assertEqual(self.t_expected_unequal_max_scores, results)

    @functools.cached_property
    def g_results_ok(self):
        # Tested elsewhere
        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_ok[:4], strict=False))))
        dicts = [{"score": sc.serialize(), "max_score": msc.serialize(), "status": st, "order": i} for i, (sc, msc, st) in enumerate(results)]
        return dict(list(zip(list(range(len(dicts))), dicts, strict=False)))

    @functools.cached_property
    def g_results_wrong(self):
        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_wrong, strict=False))))
        dicts = list(self.g_results_ok.values())
        dicts += [
            {
                "score": sc.serialize(),
                "max_score": msc.serialize(),
                "status": st,
                "order": (i + 10),
            }
            for i, (sc, msc, st) in enumerate(results)
        ]
        return dict(list(zip(list(range(len(dicts))), dicts, strict=False)))

    @functools.cached_property
    def g_results_unequal_max_scores(self):
        results = list(map(utils.threshold_linear_test_scorer, *list(zip(*self.t_results_unequal_max_scores, strict=False))))
        dicts = list(self.g_results_wrong.values())
        dicts += [
            {
                "score": sc.serialize(),
                "max_score": msc.serialize(),
                "status": st,
                "order": (i + 20),
            }
            for i, (sc, msc, st) in enumerate(results)
        ]
        return dict(list(zip(list(range(len(dicts))), dicts, strict=False)))

    def test_min_group_scorer(self):
        self.assertEqual((50, 100, "OK"), utils.min_group_scorer(self.g_results_ok))
        self.assertEqual((0, 100, "WA"), utils.min_group_scorer(self.g_results_wrong))
        with self.assertRaises(utils.UnequalMaxScores):
            utils.min_group_scorer(self.g_results_unequal_max_scores)

    def test_sum_group_scorer(self):
        self.assertEqual((349, 400, "OK"), utils.sum_group_scorer(self.g_results_ok))
        self.assertEqual((349, 600, "WA"), utils.sum_group_scorer(self.g_results_wrong))
        self.assertEqual((359, 630, "WA"), utils.sum_group_scorer(self.g_results_unequal_max_scores))

    def test_sum_score_aggregator(self):
        self.assertEqual((349, 400, "OK"), utils.sum_score_aggregator(self.g_results_ok))
        self.assertEqual((349, 600, "WA"), utils.sum_score_aggregator(self.g_results_wrong))
        self.assertEqual(
            (359, 630, "WA"),
            utils.sum_score_aggregator(self.g_results_unequal_max_scores),
        )


class TestComputeScoreLoweredReason(TestCase):
    @staticmethod
    def _test(name, score, max_score=100):
        return SimpleNamespace(
            test_name=name,
            score=None if score is None else IntegerScore(score),
            max_score=None if max_score is None else IntegerScore(max_score),
        )

    @staticmethod
    def _group(score, max_score, *, affected=False, prereqs=""):
        return SimpleNamespace(
            score=None if score is None else IntegerScore(score),
            max_score=None if max_score is None else IntegerScore(max_score),
            score_affected_by_dependency=affected,
            dependency_prereqs=prereqs,
        )

    def test_returns_none_when_score_is_full(self):
        tests = [self._test("a", 100), self._test("b", 100)]
        self.assertIsNone(utils.compute_score_lowered_reason(tests, self._group(100, 100)))

    def test_returns_none_when_score_is_undefined(self):
        # ACM-style: both score and max_score are None.
        tests = [self._test("a", None, None), self._test("b", None, None)]
        self.assertIsNone(utils.compute_score_lowered_reason(tests, self._group(None, None)))
        self.assertIsNone(utils.compute_score_lowered_reason(tests, self._group(None, 100)))
        self.assertIsNone(utils.compute_score_lowered_reason(tests, self._group(50, None)))

    def test_single_failing_test(self):
        tests = [self._test("a", 100), self._test("b", 0), self._test("c", 100)]
        reason = utils.compute_score_lowered_reason(tests, self._group(0, 100))
        self.assertEqual(reason, "Score lowered due to test b result.")

    def test_multiple_failing_tests_within_cap(self):
        tests = [self._test("a", 0), self._test("b", 50), self._test("c", 100)]
        reason = utils.compute_score_lowered_reason(tests, self._group(150, 300))
        self.assertEqual(reason, "Score lowered due to tests: a, b.")

    def test_more_than_three_failing_tests_truncates(self):
        tests = [self._test(f"t{i}", 0) for i in range(5)]
        reason = utils.compute_score_lowered_reason(tests, self._group(0, 500))
        self.assertEqual(reason, "Score lowered due to tests: t0, t1, t2 and 2 more.")

    def test_dependency_only(self):
        # Group score lowered by dependency, but no in-group test fails.
        tests = [self._test("a", 100), self._test("b", 100)]
        reason = utils.compute_score_lowered_reason(tests, self._group(0, 100, affected=True, prereqs="1, 2"))
        self.assertEqual(
            reason,
            "Score reduced due to results in prerequisite subtask(s): 1, 2",
        )

    def test_dependency_and_failing_tests_combined(self):
        tests = [self._test("a", 100), self._test("b", 50)]
        reason = utils.compute_score_lowered_reason(tests, self._group(0, 100, affected=True, prereqs="1"))
        self.assertEqual(
            reason,
            "Score lowered due to test b result. Score reduced due to results in prerequisite subtask(s): 1",
        )

    def test_no_failing_tests_no_dependency_returns_none(self):
        # Pathological: group score below max but no test is sub-full and no
        # dependency is in play. We deliberately show nothing in that case.
        tests = [self._test("a", 100), self._test("b", 100)]
        self.assertIsNone(utils.compute_score_lowered_reason(tests, self._group(50, 100)))


class TestReportDisplay(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def test_get_status_display(self):
        """Test TestReport.get_status_display() method"""
        from oioioi.contests.models import SubmissionReport

        submission = ProgramSubmission.objects.get(pk=1)
        submission_report = SubmissionReport.objects.create(submission=submission, status="ACTIVE", kind="NORMAL")

        test_report = TestReport.objects.create(
            submission_report=submission_report,
            status="OK",
            test_name="test1",
            test_group="0",
            score=IntegerScore(100),
            max_score=IntegerScore(100),
            time_used=100,
            mem_used=0,
            test_time_limit=1000,
        )
        self.assertEqual(test_report.get_status_display(), "OK")

        test_report.score = IntegerScore(0)
        test_report.max_score = IntegerScore(0)  # like in sample tests
        test_report.result_percentage_numerator = 50
        test_report.result_percentage_denominator = 1
        test_report.save()
        self.assertEqual(test_report.get_status_display(), "Partially OK (50%)")

        test_report.status = "WA"
        test_report.save()
        self.assertEqual(test_report.get_status_display(), "Wrong answer")


class TestUserOutsGenerating(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_another_submission",
        "test_permissions",
    ]

    def test_generate_action_for_all_verdicts_and_feedback(self):
        self.assertTrue(self.client.login(username="test_admin"))
        url = reverse("submission", kwargs={"contest_id": "c", "submission_id": 1})
        generate_url = reverse("generate_user_output", kwargs={"contest_id": "c", "testreport_id": 3})
        for status, comment, percentage in (
            ("OK", "", None),
            ("OK", "Accepted alternative answer", None),
            ("OK", "", 50),
            ("WA", "", None),
            ("TLE", "", None),
            ("RE", "", None),
        ):
            with self.subTest(status=status, comment=comment, percentage=percentage):
                TestReport.objects.filter(pk=3).update(
                    status=status, comment=comment, result_percentage_numerator=percentage, result_percentage_denominator=1 if percentage else None
                )
                response = self.client.get(url)
                self.assertContains(response, f'data-post-url="{generate_url}"', count=1)

    def test_generate_action_permissions(self):
        url = reverse("submission", kwargs={"contest_id": "c", "submission_id": 1})
        generate_url = reverse("generate_user_output", kwargs={"contest_id": "c", "testreport_id": 3})
        problem = ProgramSubmission.objects.get(pk=1).problem_instance.problem
        for username, enabled, allowed in (("test_admin", False, True), ("test_observer", False, True), ("test_user", False, False), ("test_user", True, True)):
            with self.subTest(username=username, enabled=enabled):
                ReportActionsConfig.objects.update_or_create(problem=problem, defaults={"can_user_generate_outs": enabled})
                self.assertTrue(self.client.login(username=username))
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                if allowed:
                    self.assertContains(response, f'data-post-url="{generate_url}"', count=1)
                else:
                    self.assertNotContains(response, "[generate out]")
                    self.assertEqual(self.client.post(generate_url).status_code, 403)

        with fake_time(datetime(2012, 7, 29, 11, 11, tzinfo=UTC)):
            response = self.client.get(url)
            self.assertNotContains(response, f'data-post-url="{generate_url}"')
            self.assertEqual(self.client.post(generate_url).status_code, 403)

        other_generate_url = reverse("generate_user_output", kwargs={"contest_id": "c", "testreport_id": 9})
        Submission.objects.filter(pk=2).update(user=User.objects.get(username="test_user2"))
        self.assertEqual(self.client.post(other_generate_url).status_code, 403)

    def test_no_actions_for_deleted_test_or_interactive_problem(self):
        self.assertTrue(self.client.login(username="test_admin"))
        url = reverse("submission", kwargs={"contest_id": "c", "submission_id": 1})
        generate_url = reverse("generate_user_output", kwargs={"contest_id": "c", "testreport_id": 3})
        TestReport.objects.filter(pk=3).update(test=None)
        response = self.client.get(url)
        self.assertNotContains(response, f'data-post-url="{generate_url}"')

        problem = ProgramSubmission.objects.get(pk=1).problem_instance.problem
        problem.controller_name = "oioioi.interactive.controllers.InteractiveProblemController"
        problem.save()
        response = self.client.get(url)
        self.assertNotContains(response, "[generate out]")
        self.assertNotContains(response, "Generate all")
        self.assertNotContains(response, "usr-out")

    def test_admin_generated_output_visibility(self):
        test = TestReport.objects.get(pk=3)
        test.output_file.save("user.out", ContentFile(b"3\n"))
        UserOutGenStatus.objects.create(testreport=test, status="OK", visible_for_user=False)
        ReportActionsConfig.objects.create(problem=test.submission_report.submission.problem_instance.problem, can_user_generate_outs=True)
        url = reverse("submission", kwargs={"contest_id": "c", "submission_id": 1})
        download_url = reverse("download_user_output", kwargs={"contest_id": "c", "testreport_id": test.pk})
        generate_url = reverse("generate_user_output", kwargs={"contest_id": "c", "testreport_id": test.pk})
        self.assertTrue(self.client.login(username="test_admin"))
        self.assertContains(self.client.get(url), f'href="{download_url}"', count=1)
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(url)
        self.assertNotContains(response, f'href="{download_url}"')
        self.assertContains(response, f'data-post-url="{generate_url}"', count=1)
        self.assertEqual(self.client.get(download_url).status_code, 404)
        self.assertEqual(self.client.post(generate_url).status_code, 302)
        self.assertContains(self.client.get(url), f'href="{download_url}"', count=1)
        self.assertEqual(self.client.get(download_url).status_code, 200)

    def test_report_after_generate(self):
        self.assertTrue(self.client.login(username="test_admin"))
        contest = Contest.objects.get()
        submission = ProgramSubmission.objects.get(pk=1)
        url = reverse(
            "submission",
            kwargs={"contest_id": contest.id, "submission_id": submission.id},
        )
        # test generate out href visibility
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "[generate out]", count=6)
        self.assertContains(response, "Generate all", count=4)

        # test download out href visibility
        testreport = TestReport.objects.get(pk=6)
        # path to any existing file
        testreport.output_file = get_test_filename("sum-various-results.cpp")
        testreport.save()
        response = self.client.get(url)
        self.assertContains(response, "[generate out]", count=5)
        self.assertNotContains(response, "[download out]")
        self.assertContains(response, "usr-out", count=1)

        # test filtering reports to generate user outs
        factory = RequestFactory()
        request = factory.request()
        request.contest = contest
        request.user = User.objects.get(username="test_admin")

        # test filtering and setting as processing test reports
        testreports = TestReport.objects.filter(submission_report=2)
        filtered = _testreports_to_generate_outs(request, testreports)
        # note that report with pk=6 related with test pk=3 has got
        # assigned output, so 3 lefts; 2 of them has AC status
        self.assertEqual(filtered, [2, 6, 5])
        # now all of that three are processing
        response = self.client.get(url)
        self.assertContains(response, "[processing]", count=3)
        filtered = _testreports_to_generate_outs(request, testreports)
        self.assertEqual(filtered, [])

        # test report visibility for user without permission
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "[processing]")
        self.assertNotContains(response, "Generate all")

        # test report visibility for user with permission
        ReportActionsConfig(problem=submission.problem_instance.problem, can_user_generate_outs=True).save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        # Note that 3 test are processing (by admin), what user does not see
        self.assertNotContains(response, "Processing")
        self.assertContains(response, "[generate out]", count=5)
        # one test has assigned output (e.g. generated by system)
        self.assertNotContains(response, "[download out]")
        self.assertContains(response, "usr-out", count=1)
        self.assertContains(response, "Generate all", count=4)

        # clicking generate on test which is already generated but by admin
        gen_url = reverse("generate_user_output", kwargs={"testreport_id": 5})
        response = self.client.post(gen_url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "[generate out]", count=4)
        self.assertContains(response, "[processing]", count=1)

    @needs_linux
    def test_generate_and_download_user_permission(self):
        self.assertTrue(self.client.login(username="test_user"))
        self.client.get("/c/c/")  # 'c' becomes the current contest

        submission = ProgramSubmission.objects.get(pk=1)
        # Test 3 is OK without feedback and must support individual generation.
        gen_url = reverse("generate_user_output", kwargs={"testreport_id": 3})
        down_one_url = reverse("download_user_output", kwargs={"testreport_id": 3})
        down_all_url = reverse("download_user_output", kwargs={"submission_report_id": 2})

        # post required for generate
        response = self.client.get(gen_url, follow=True)
        self.assertEqual(response.status_code, 405)
        response = self.client.post(gen_url, follow=True)
        self.assertEqual(response.status_code, 403)
        response = self.client.get(down_one_url, follow=True)
        self.assertEqual(response.status_code, 403)
        response = self.client.get(down_all_url, follow=True)
        self.assertEqual(response.status_code, 403)

        # test report visibility for user with permission
        ReportActionsConfig(problem=submission.problem_instance.problem, can_user_generate_outs=True).save()
        response = self.client.post(gen_url, follow=True)
        self.assertEqual(response.status_code, 200)
        response = self.client.get(down_one_url, follow=True)
        self.assertEqual(response.status_code, 200)
        response = self.client.get(down_all_url, follow=True)
        self.assertEqual(response.status_code, 404)

        # test if results have not been published yet (2012-07-31)
        with fake_time(datetime(2012, 7, 29, 11, 11, tzinfo=UTC)):
            response = self.client.post(gen_url, follow=True)
            self.assertEqual(response.status_code, 403)


class TestAdminInOutDownload(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    def test_report_href_visibility(self):
        self.assertTrue(self.client.login(username="test_admin"))
        contest = Contest.objects.get()
        submission = ProgramSubmission.objects.get(pk=1)
        url = reverse(
            "submission",
            kwargs={"contest_id": contest.id, "submission_id": submission.id},
        )
        # test download in / out hrefs visibility
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        no_whitespaces_content = re.sub(r"\s*", "", response.content.decode("utf-8"))

        self.assertEqual(no_whitespaces_content.count(">out</a>"), 6)
        self.assertEqual(no_whitespaces_content.count(">in</a>"), 6)


class ContestWithJudgeInfoController(ProgrammingContestController):
    judged = False

    def submission_judged(self, submission, rejudged=False):
        super().submission_judged(submission, rejudged)
        ContestWithJudgeInfoController.judged = True


class TestOutputOnlySubmissionFile(TestCase, SubmitFileMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
    ]

    def test_submission_file_is_kept_after_judging(self):
        problem_instance = ProblemInstance.objects.get()
        ProblemAllowedLanguage.objects.create(problem=problem_instance.problem, language="Output-only")
        contest = Contest.objects.get()
        contest.controller_name = "oioioi.programs.tests.ContestWithJudgeInfoController"
        contest.save()
        self.assertTrue(self.client.login(username="test_user"))

        ContestWithJudgeInfoController.judged = False
        response = self.submit_file(contest, problem_instance, file_size=16, file_name="out.txt")
        self._assertSubmitted(contest, response)
        self.assertTrue(ContestWithJudgeInfoController.judged)

        submission = ProgramSubmission.objects.latest("id")
        self.assertEqual(submission.source_file.read(), b"a" * 16)

    def test_delete_executable_compares_paths_without_version(self):
        with mock.patch("oioioi.programs.handlers.get_client") as get_client:
            delete_executable({"source_file": "/submissions/c/1.txt@1", "compiled_file": "/submissions/c/1.txt@2"})
            get_client().delete_file.assert_not_called()
            delete_executable({"source_file": "/submissions/c/2.cpp@1", "compiled_file": "/eval/c/2/1-exe@1"})
            get_client().delete_file.assert_called_once_with("/eval/c/2/1-exe@1")


class TestRejudge(TestCase, SubmitFileMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_extra_problem",
        "test_another_submission",
    ]

    def _set_active_tests(self, active_tests, all_tests):
        for test in all_tests:
            test.is_active = test.name in active_tests
            test.save()

    def _test_rejudge(
        self,
        submit_active_tests,
        rejudge_active_tests,
        rejudge_type,
        tests_subset,
        expected_ok,
        expected_re,
    ):
        self.assertTrue(self.client.login(username="test_user"))

        contest = Contest.objects.get()
        contest.controller_name = "oioioi.programs.tests.ContestWithJudgeInfoController"
        contest.save()

        pi = ProblemInstance.objects.get(id=1)
        all_tests = Test.objects.filter(problem_instance=pi)

        self._set_active_tests(submit_active_tests, all_tests)

        submission = ProgramSubmission.objects.filter(id=3)
        if submission.exists():
            submission.delete()

        good_code = "int main(void) { return 0; }"
        bad_code = "int main(void) { return 1; }"

        ContestWithJudgeInfoController.judged = False
        self.submit_code(contest, pi, good_code)
        self.assertTrue(ContestWithJudgeInfoController.judged)

        submission = ProgramSubmission.objects.all().latest("id")

        reports = TestReport.objects.filter(submission_report__submission=submission, submission_report__status="ACTIVE")
        for r in reports:
            self.assertIn(r.test_name, submit_active_tests)
            self.assertNotEqual(r.status, "RE")

        submission.source_file.save("file.c", ContentFile(bad_code))

        self._set_active_tests(rejudge_active_tests, all_tests)

        ContestWithJudgeInfoController.judged = False
        submission.problem_instance.controller.judge(
            submission,
            is_rejudge=True,
            extra_args={"tests_to_judge": tests_subset, "rejudge_type": rejudge_type},
        )
        self.assertTrue(ContestWithJudgeInfoController.judged)

        reports = TestReport.objects.filter(submission_report__submission=submission, submission_report__status="ACTIVE")

        for r in reports:
            name = r.test_name
            status = r.status
            self.assertTrue((status == "RE") == (name in expected_re))
            self.assertTrue((status == "OK") == (name in expected_ok))

    def test_rejudge_full(self):
        self._test_rejudge(
            ["0", "1ocen", "1b", "3"],
            ["0", "1a", "1b", "2"],
            "FULL",
            [],
            [],
            ["0", "1a", "1b", "2"],
        )

        self._test_rejudge(["0", "1ocen"], [], "FULL", {}, [], [])

    def test_rejudge_judged(self):
        self._test_rejudge(
            ["0", "1ocen", "1b", "3"],
            ["0", "1ocen", "1b", "3"],
            "JUDGED",
            ["0", "1a", "2", "3"],
            ["1ocen", "1b"],
            ["0", "3"],
        )

        self._test_rejudge(
            ["0", "1ocen", "1b", "3"],
            [],
            "JUDGED",
            ["0", "1a", "2", "3"],
            ["1ocen", "1b"],
            ["0", "3"],
        )

    def test_rejudge_new(self):
        self._test_rejudge(
            ["0", "1ocen", "1b", "3"],
            ["0", "1a", "1b", "2", "3"],
            "NEW",
            [],
            ["0", "1b", "3"],
            ["1a", "2"],
        )


class TestLimitsLimits(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
    ]

    form_data = {
        "test_set-TOTAL_FORMS": 6,
        "test_set-INITIAL_FORMS": 6,
        "test_set-MIN_NUM_FORMS": 0,
        "test_set-MAX_NUM_FORMS": 0,
        "test_set-0-time_limit": 1000,
        "test_set-0-memory_limit": 1,
        "test_set-0-max_score": 10,
        "test_set-0-is_active": "on",
        "test_set-0-problem_instance": 1,
        "test_set-0-id": 1,
        "test_set-1-time_limit": 1000,
        "test_set-1-memory_limit": 10,
        "test_set-1-max_score": 10,
        "test_set-1-is_active": "on",
        "test_set-1-problem_instance": 1,
        "test_set-1-id": 4,
        "test_set-2-time_limit": 1000,
        "test_set-2-memory_limit": 10,
        "test_set-2-max_score": 10,
        "test_set-2-is_active": "on",
        "test_set-2-problem_instance": 1,
        "test_set-2-id": 2,
        "test_set-3-time_limit": 1001,
        "test_set-3-memory_limit": 10,
        "test_set-3-max_score": 10,
        "test_set-3-is_active": "on",
        "test_set-3-problem_instance": 1,
        "test_set-3-id": 3,
        "test_set-4-time_limit": 1000,
        "test_set-4-memory_limit": 101,
        "test_set-4-max_score": 10,
        "test_set-4-is_active": "on",
        "test_set-4-problem_instance": 1,
        "test_set-4-id": 5,
        "test_set-5-time_limit": 1000,
        "test_set-5-memory_limit": 101,
        "test_set-5-max_score": 10,
        "test_set-5-is_active": "on",
        "test_set-5-problem_instance": 1,
        "test_set-5-id": 6,
        "test_set-__prefix__-time-limit": "",
        "test_set-__prefix__-memory-limit": "",
        "test_set-__prefix__-max_score": 10,
        "test_set-__prefix__-is_active": "on",
        "test_set-__prefix__-problem_instance": 3,
        "test_set-__prefix__-id": "",
        "_continue": "Zapisz+i+kontynuuj+edycj%C4%99",
        "round": 1,
        "short_name": "zad1",
        "submissions_limit": 10,
        "scores_reveal_config-TOTAL_FORMS": 1,
        "scores_reveal_config-INITIAL_FORMS": 0,
        "scores_reveal_config-MIN_NUM_FORMS": 0,
        "scores_reveal_config-MAX_NUM_FORMS": 1,
        "test_run_config-TOTAL_FORMS": 1,
        "test_run_config-INITIAL_FORMS": 0,
        "test_run_config-MIN_NUM_FORMS": 0,
        "test_run_config-MAX_NUM_FORMS": 1,
        "paprobleminstancedata-TOTAL_FORMS": 1,
        "paprobleminstancedata-INITIAL_FORMS": 0,
        "paprobleminstancedata-MIN_NUM_FORMS": 0,
        "paprobleminstancedata-MAX_NUM_FORMS": 1,
    }

    def edit_settings(self):
        self.assertTrue(self.client.login(username="test_admin"))
        self.client.get("/c/c/")
        return self.client.post(
            reverse(
                "oioioiadmin:contests_probleminstance_change",
                kwargs={"contest_id": "c"},
                args=[1],
            ),
            self.form_data,
            follow=True,
        )

    @override_settings(MAX_TEST_TIME_LIMIT_PER_PROBLEM=6000)
    def test_time_limit(self):
        response = self.edit_settings()
        self.assertContains(
            response,
            "Sum of time limits for all tests is too big. It's 7s, but it shouldn't exceed 6s.",
            html=True,
        )

    @override_settings(MAX_MEMORY_LIMIT_FOR_TEST=100)
    def test_memory_limit(self):
        response = self.edit_settings()
        self.assertContains(
            response,
            escape(f"Memory limit mustn't be greater than {settings.MAX_MEMORY_LIMIT_FOR_TEST}KiB."),
        )


class TestCompiler(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
        "test_compilers",
    ]

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C", "type": "main"},
            "C++": {"display_name": "C++", "type": "main"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "C++": ["cpp", "cc"]})
    @override_settings(
        AVAILABLE_COMPILERS={
            "C": {"gcc": {"display_name": "GNU C Compiler"}},
            "C++": {
                "gcc": {"display_name": "GNU C Compiler"},
                "clang": {"display_name": "Clang - LLVM compiler front end"},
            },
        }
    )
    def test_submit_view(self):
        self.assertTrue(self.client.login(username="test_user"))
        contest = Contest.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})
        response = self.client.get(url)
        self.assertContains(response, '<option value="C">C (GNU C Compiler)</option>', html=True)
        self.assertContains(
            response,
            '<option value="C++">C++ (Clang - LLVM compiler front end)</option>',
            html=True,
        )
        self.assertNotContains(response, "gcc")
        self.assertNotContains(response, "clang")

    @override_settings(
        AVAILABLE_COMPILERS={
            "C": {"gcc": {"display_name": "gcc"}, "clang": {"display_name": "clang"}},
            "Python": {"python": {"display_name": "python"}},
        }
    )
    def test_compiler_hints_view(self):
        self.assertTrue(self.client.login(username="test_admin"))

        def get_query_url(query):
            url = reverse("get_compiler_hints")
            return url + "?" + urllib.parse.urlencode({"language": query})

        response = self.client.get(get_query_url("C"), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "gcc")
        self.assertContains(response, "clang")
        self.assertNotContains(response, "python")
        self.assertNotContains(response, "g++")

        response = self.client.get(get_query_url("Python"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "python")
        self.assertNotContains(response, "gcc")
        self.assertNotContains(response, "clang")
        self.assertNotContains(response, "g++")

        response = self.client.get(get_query_url("Java"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "gcc")
        self.assertNotContains(response, "java")
        self.assertNotContains(response, "python")
        self.assertNotContains(response, "clang")

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "Python": {"display_name": "Python"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    def test_contest_admin_inline(self):
        self.assertTrue(self.client.login(username="test_admin"))

        contest = Contest.objects.get()
        url = reverse("oioioiadmin:contests_contest_change", args=(quote(contest.id),)) + "?simple=true"
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "C")
        self.assertContains(response, "Python")

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "Python": {"display_name": "Python"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    def test_contest_contest_admin_inline(self):
        self.assertTrue(self.client.login(username="test_contest_admin"))

        contest = Contest.objects.get()
        url = reverse("oioioiadmin:contests_contest_change", args=(quote(contest.id),)) + "?simple=true"
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "C")
        self.assertContains(response, "Python")

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "Python": {"display_name": "Python"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    def test_problem_admin_inline(self):
        self.assertTrue(self.client.login(username="test_admin"))

        problem = Problem.objects.get()

        self.client.get("/c/c/")  # 'c' becomes the current contest
        url = reverse("oioioiadmin:problems_problem_change", args=(problem.id,))

        response = self.client.get(url, follow=True)
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "C")
        self.assertContains(response, "Python")

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C", "type": "main"},
            "Python": {"display_name": "Python", "type": "extra"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    @override_settings(
        AVAILABLE_COMPILERS={
            "C": {"gcc": {"display_name": "gcc"}, "clang": {"display_name": "clang"}},
            "Python": {"python": {"display_name": "python"}},
        }
    )
    @override_settings(DEFAULT_COMPILERS={"C": "gcc", "Python": "python"})
    def test_check_compiler_config_valid(self):
        check_compilers_config()

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "Python": {"display_name": "Python"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    @override_settings(
        AVAILABLE_COMPILERS={
            "C": {"gcc": {"display_name": "gcc"}, "clang": {"display_name": "clang"}},
            "Python": {"python": {"display_name": "python"}},
        }
    )
    @override_settings(DEFAULT_COMPILERS={"C": "gcc", "Python": "python3"})
    def test_check_compiler_config_invalid_compiler(self):
        with self.assertRaises(ImproperlyConfigured):
            check_compilers_config()

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "Python": {"display_name": "Python"},
        }
    )
    @override_settings(SUBMITTABLE_EXTENSIONS={"C": ["c"], "Python": ["py"]})
    @override_settings(AVAILABLE_COMPILERS={"C": {"gcc": {"display_name": "gcc"}, "clang": {"display_name": "clang"}}})
    @override_settings(DEFAULT_COMPILERS={"C": "gcc", "Python": "python"})
    def test_check_compiler_config_no_compiler(self):
        with self.assertRaises(ImproperlyConfigured):
            check_compilers_config()


# sioworkers v1.5.11 registers no Python compiler entry point; these ids are configured
# in default_settings but not yet provided by sioworkers (see #934).
COMPILERS_MISSING_FROM_SIOWORKERS = {"python", "system-python"}


class TestDefaultSettingsCompilerIds(SimpleTestCase):
    """Compiler ids in default_settings must exist in the installed sioworkers (#934).

    test_settings replaces AVAILABLE_COMPILERS and DEFAULT_COMPILERS, so the production
    dicts are otherwise never checked against sioworkers.
    """

    def _sioworkers_compilers(self):
        names = {ep.name for ep in importlib.metadata.entry_points(group="sio.compilers")}
        self.assertTrue(names, "sioworkers is not installed or registers no compilers")
        return names

    def _check(self, available, defaults):
        known = self._sioworkers_compilers()
        for language, compilers in available.items():
            for compiler_id in compilers:
                if compiler_id in COMPILERS_MISSING_FROM_SIOWORKERS:
                    continue
                with self.subTest(language=language, compiler=compiler_id):
                    # sio.compilers.job looks the compiler up by the part before the first dot.
                    self.assertIn(compiler_id.split(".")[0], known)
        for language, compiler_id in defaults.items():
            with self.subTest(default_for=language):
                self.assertIn(compiler_id, available[language])

    def test_available_compilers_exist_in_sioworkers(self):
        self._check(default_settings.AVAILABLE_COMPILERS, default_settings.DEFAULT_COMPILERS)

    def test_system_compilers_exist_in_sioworkers(self):
        self._check(default_settings.SYSTEM_COMPILERS, default_settings.SYSTEM_DEFAULT_COMPILERS)


@pytest.mark.skip(reason="Migrations have already been applied at the production")
class TestMaxScoreMigration(TestCaseMigrations):
    migrate_from = "0012_testreport_max_score"
    migrate_to = "0014_remove_testreport_test_max_score"

    def make_report(self, problem_id, contest, apps, max_score):
        if not Problem.objects.filter(id=problem_id).exists():
            Problem(id=problem_id).save()

        problem_instance_model = apps.get_model("contests", "ProblemInstance")
        submission_model = apps.get_model("contests", "Submission")
        submission_report_model = apps.get_model("contests", "SubmissionReport")
        test_report_model = apps.get_model("programs", "TestReport")

        problem_instance = problem_instance_model.objects.create(
            contest=contest,
            short_name=str(problem_id),
            contest_id=contest.id,
            problem_id=problem_id,
        )

        submission = submission_model.objects.create(problem_instance=problem_instance)
        submission_report = submission_report_model.objects.create(submission=submission)

        test_report = test_report_model.objects.create(submission_report=submission_report, test_max_score=max_score, time_used=1)

        return test_report

    def setUpBeforeMigration(self, apps):
        contest_model = apps.get_model("contests", "Contest")

        default_contest = contest_model.objects.create(id=1, controller_name="oioioi.contests.controllers.ContestController")
        pa_contest = contest_model.objects.create(id=2, controller_name="oioioi.pa.controllers.PAContestController")
        acm_contest = contest_model.objects.create(id=3, controller_name="oioioi.acm.controllers.ACMContestController")

        self.default_report_id = self.make_report(1, default_contest, apps, 100).id

        self.pa_report_id = self.make_report(2, pa_contest, apps, 100).id
        self.pa_report_zero_id = self.make_report(22, pa_contest, apps, 0).id

        self.acm_report_id = self.make_report(3, acm_contest, apps, 100).id

    def test(self):
        test_report_model = self.apps.get_model("programs", "TestReport")

        self.assertEqual(
            test_report_model.objects.get(pk=self.default_report_id).max_score.to_int(),
            100,
        )

        self.assertEqual(test_report_model.objects.get(pk=self.pa_report_id).max_score.to_int(), 1)
        self.assertEqual(
            test_report_model.objects.get(pk=self.pa_report_zero_id).max_score.to_int(),
            0,
        )

        self.assertTrue(test_report_model.objects.get(pk=self.acm_report_id).max_score is None)


class TestReportDisplayTypes(TestCase):
    fixtures = ["admin_admin", "test_users", "test_report_display_test"]

    def test_oi_display(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("submission", kwargs={"contest_id": "oi", "submission_id": 7})
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, "submission--TLE", count=2)
        # The RE row also has a feedback margin cell with the same status class.
        self.assertContains(response, "submission--RE", count=3)
        self.assertContains(response, "submission--WA", count=2)

        self.assertContains(response, "submission--OK", count=18)
        self.assertContains(response, 'submission--OK"', count=2)

        # Partial scores and half-time notes each add one status cell.
        self.assertContains(response, "submission--OK100", count=3)
        self.assertContains(response, "submission--OK75", count=3)
        self.assertContains(response, "submission--OK50", count=3)
        self.assertContains(response, "submission--OK25", count=3)
        self.assertContains(response, "submission--OK0", count=4)

    def test_signal_hint(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("submission", kwargs={"contest_id": "oi", "submission_id": 7})
        response = self.client.get(url, follow=True)

        self.assertContains(response, "Most common causes of the SIGABRT signal")

    def test_acm_display(self):
        self.assertTrue(self.client.login(username="admin"))
        url = reverse("submission", kwargs={"contest_id": "acm", "submission_id": 9})
        response = self.client.get(url, follow=True)

        self.assertContains(response, "submission--TLE", count=2)
        # The RE row also has a feedback margin cell with the same status class.
        self.assertContains(response, "submission--RE", count=4)
        self.assertContains(response, "submission--WA", count=2)

        self.assertContains(response, "submission--OK", count=12)
        self.assertContains(response, 'submission--OK"', count=12)

        self.assertNotContains(response, "submission--OK100")
        self.assertNotContains(response, "submission--OK75")
        self.assertNotContains(response, "submission--OK50")
        self.assertNotContains(response, "submission--OK25")
        self.assertNotContains(response, "submission--OK0")

    def test_pa_display(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("submission", kwargs={"contest_id": "pa", "submission_id": 11})
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, "submission--TLE", count=2)
        # The RE row also has a feedback margin cell with the same status class.
        self.assertContains(response, "submission--RE", count=3)
        self.assertContains(response, "submission--WA", count=2)

        self.assertContains(response, "submission--OK", count=13)
        self.assertContains(response, 'submission--OK"', count=2)

        self.assertContains(response, "submission--OK100", count=10)
        self.assertNotContains(response, "submission--OK75")
        self.assertNotContains(response, "submission--OK50")
        self.assertContains(response, "submission--OK25", count=1)
        self.assertNotContains(response, "submission--OK0")

    def test_half_time_exceeded_shown_for_threshold_contest(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("submission", kwargs={"contest_id": "oi", "submission_id": 7})
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        # Tests 1c (7216ms), 1b (5159ms), 2a (8108ms), 2b (8787ms) all have
        # time_used * 2 > test_time_limit (10000ms) and status OK.
        self.assertContains(response, "Half of the time limit exceeded.", count=4)
        self.assertContains(response, "test-feedback-toggle")
        self.assertContains(response, "Expand all")

    def test_half_time_exceeded_not_shown_for_non_threshold_contest(self):
        self.assertTrue(self.client.login(username="admin"))
        url = reverse("submission", kwargs={"contest_id": "acm", "submission_id": 9})
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Half of the time limit exceeded.")

    def test_checker_graded_verdict(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("submission", kwargs={"contest_id": "oi", "submission_id": 7})
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200)
        # Test 1a (pk=57) has result_percentage_numerator=75, result_percentage_denominator=1
        # so result_percentage="75" → "Checker granted <b>75%</b> points." appears once.
        self.assertContains(response, "Checker granted", count=1)
        self.assertContains(response, "75%", count=2)  # once in the table and once in the feedback
        self.assertContains(response, 'id="test-feedback-')


class TestAllowedLanguages(TestCase, SubmitFileMixin):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_permissions",
        "test_compilers",
    ]

    @override_settings(
        SUBMITTABLE_LANGUAGES={
            "C": {"display_name": "C"},
            "C++": {"display name": "C++"},
            "Python": {"display_name": "Python"},
        }
    )
    def setUp(self):
        self.problem = Problem.objects.get()
        self.problem_instance = ProblemInstance.objects.get()
        self.assertTrue(self.client.login(username="test_user"))

    def test_empty_whitelist(self):
        allowed_languages = get_allowed_languages_dict(self.problem_instance)
        self.assertIn("Python", allowed_languages)
        self.assertIn("C", allowed_languages)
        self.assertIn("C++", allowed_languages)
        self.assertNotIn("Output-only", allowed_languages)

    def test_allowed_languages_dict(self):
        ProblemAllowedLanguage.objects.create(problem=self.problem, language="C")
        ProblemAllowedLanguage.objects.create(problem=self.problem, language="C++")
        ProblemAllowedLanguage.objects.create(problem=self.problem, language="Output-only")
        allowed_languages = get_allowed_languages_dict(self.problem_instance)
        self.assertNotIn("Python", allowed_languages)
        self.assertIn("C", allowed_languages)
        self.assertIn("C++", allowed_languages)
        self.assertIn("Output-only", allowed_languages)

    def test_disallowed_language_submit_attempt(self):
        ProblemAllowedLanguage.objects.create(problem=self.problem, language="C")
        contest = Contest.objects.get()
        response = self.submit_code(contest, self.problem_instance, prog_lang="Python")
        self.assertContains(response, "Select a valid choice. Python is not one")
        response = self.submit_code(contest, self.problem_instance, "some code", prog_lang="C")
        self._assertSubmitted(contest, response)

    def test_disallowed_preferred_language_not_selected(self):
        ProblemAllowedLanguage.objects.create(problem=self.problem, language="C")
        user = User.objects.get(username="test_user")
        ensure_preferences_exist_for_user(user)
        user.userpreferences.programming_language = "Python"
        user.userpreferences.save()

        contest = Contest.objects.get()
        response = self.client.get(reverse("submit", kwargs={"contest_id": contest.id}))
        field = response.context["form"].fields[form_field_id_for_langs(self.problem_instance)]
        self.assertIsNone(field.initial)

        user.userpreferences.programming_language = "C"
        user.userpreferences.save()
        response = self.client.get(reverse("submit", kwargs={"contest_id": contest.id}))
        field = response.context["form"].fields[form_field_id_for_langs(self.problem_instance)]
        self.assertEqual(field.initial, "C")


class TestLanguageOverrideForTest(TestCase):
    fixtures = ["test_contest", "test_full_package", "test_problem_instance"]

    def setUp(self):
        self.problem_instance = ProblemInstance.objects.get()

    def test_proper_env_override(self):
        initial_env = {
            "problem_instance_id": self.problem_instance.id,
            "language": "cpp",
            "extra_args": {},
            "is_rejudge": False,
        }
        tests = list(Test.objects.filter(problem_instance=self.problem_instance))
        # Add override to one test.
        LanguageOverrideForTest.objects.create(test=tests[0], time_limit=1, memory_limit=2, language="cpp")
        env_with_tests = collect_tests(initial_env)
        # Check overriden one.
        self.assertEqual(env_with_tests["tests"]["0"]["exec_time_limit"], 1)
        self.assertEqual(env_with_tests["tests"]["0"]["exec_mem_limit"], 2)
        # Check not overriden one.
        self.assertEqual(env_with_tests["tests"]["1a"]["exec_time_limit"], tests[1].time_limit)
        self.assertEqual(env_with_tests["tests"]["1a"]["exec_mem_limit"], tests[1].memory_limit)


class TestOICompare(TestCase):
    fixtures = ["test_contest", "test_problem_instance", "test_full_package"]

    def test_format(self):
        contest = Contest.objects.get()
        pi = ProblemInstance.objects.get()
        for format_contest, format_problem, expected in [
            (None, None, "abbreviated"),
            ("terse", None, "terse"),
            ("terse", "abbreviated", "abbreviated"),
            (None, "terse", "terse"),
        ]:
            CheckerFormatForContest.objects.all().delete()
            CheckerFormatForProblem.objects.all().delete()
            if format_problem is not None:
                CheckerFormatForProblem.objects.create(problem_instance=pi, format=format_problem)
            if format_contest is not None:
                CheckerFormatForContest.objects.create(contest=contest, format=format_contest)

            self.assertEqual(get_checker_format(pi), expected)


class TestApplySubtaskDependencies(TestCase):
    """Tests for the apply_subtask_dependencies handler."""

    def _make_env(
        self,
        tests,
        test_results,
        group_results,
        subtask_dependencies=None,
        group_scorer="oioioi.programs.utils.min_group_scorer",
    ):
        env = {
            "tests": tests,
            "test_results": test_results,
            "group_results": group_results,
            "group_scorer": group_scorer,
            "compilation_result": "OK",
        }
        if subtask_dependencies is not None:
            env["subtask_dependencies"] = subtask_dependencies
        return env

    def _make_test(self, group, kind="NORMAL", order=0):
        return {"group": group, "kind": kind, "order": order}

    def _make_result(self, score, max_score, status="OK", order=0):
        if score is not None and max_score:
            result_percentage = (100 * score, max_score)
        else:
            result_percentage = (0, 1)
        return {
            "score": IntegerScore(score).serialize() if score is not None else None,
            "max_score": IntegerScore(max_score).serialize() if max_score is not None else None,
            "status": status,
            "order": order,
            "result_percentage": result_percentage,
        }

    def _make_group_result(self, score, max_score, status="OK"):
        return {
            "score": IntegerScore(score).serialize() if score is not None else None,
            "max_score": IntegerScore(max_score).serialize() if max_score is not None else None,
            "status": status,
        }

    def test_no_dependencies_is_noop(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={"1a": self._make_test("1")},
            test_results={"1a": self._make_result(10, 10)},
            group_results={"1": self._make_group_result(10, 10)},
        )
        original_score = env["group_results"]["1"]["score"]
        result = apply_subtask_dependencies(env)
        self.assertEqual(result["group_results"]["1"]["score"], original_score)
        self.assertNotIn("groups_affected_by_dependency", result)

    def test_empty_dependencies_dict_is_noop(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={"1a": self._make_test("1")},
            test_results={"1a": self._make_result(10, 10)},
            group_results={"1": self._make_group_result(10, 10)},
            subtask_dependencies={},
        )
        result = apply_subtask_dependencies(env)
        self.assertNotIn("groups_affected_by_dependency", result)

    def test_all_pass_no_score_change(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "1b": self._make_test("1", order=1),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(10, 10, order=0),
                "1b": self._make_result(10, 10, order=1),
                "2a": self._make_result(20, 20, order=0),
            },
            group_results={
                "1": self._make_group_result(10, 10),
                "2": self._make_group_result(20, 20),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(20),
        )
        self.assertFalse(result["groups_affected_by_dependency"]["2"]["affected"])

    def test_prereq_failure_lowers_score(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(7, 10, status="WA", order=0),
                "2a": self._make_result(20, 20, order=0),
            },
            group_results={
                "1": self._make_group_result(7, 10, status="WA"),
                "2": self._make_group_result(20, 20),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        # 7/10 normalized to 20-scale = 14/20; min(20, 14) = 14
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(14),
        )
        self.assertTrue(result["groups_affected_by_dependency"]["2"]["affected"])

    def test_prereq_zero_score_zeros_dependent(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(0, 10, status="WA", order=0),
                "2a": self._make_result(20, 20, order=0),
            },
            group_results={
                "1": self._make_group_result(0, 10, status="WA"),
                "2": self._make_group_result(20, 20),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(0),
        )
        self.assertTrue(result["groups_affected_by_dependency"]["2"]["affected"])

    def test_multiple_prerequisites(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
                "3a": self._make_test("3", order=0),
            },
            test_results={
                "1a": self._make_result(10, 10, order=0),
                "2a": self._make_result(5, 10, status="WA", order=0),
                "3a": self._make_result(10, 10, order=0),
            },
            group_results={
                "1": self._make_group_result(10, 10),
                "2": self._make_group_result(5, 10, status="WA"),
                "3": self._make_group_result(10, 10),
            },
            subtask_dependencies={"3": ["1", "2"]},
        )
        result = apply_subtask_dependencies(env)
        # Group 2 test 2a: 5/10 stays 5/10 on group 3's scale
        # Combined min: min(10, 10, 5) = 5
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["3"]["score"]),
            IntegerScore(5),
        )
        self.assertTrue(result["groups_affected_by_dependency"]["3"]["affected"])

    def test_different_max_scores_normalization(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(8, 10, order=0),
                "2a": self._make_result(20, 20, order=0),
            },
            group_results={
                "1": self._make_group_result(8, 10),
                "2": self._make_group_result(20, 20),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        # 8/10 normalized to 20-scale = round(8*20/10) = 16
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(16),
        )

    def test_sum_group_scorer_clamp(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(10, 10, order=0),
                "2a": self._make_result(10, 10, order=0),
            },
            group_results={
                "1": self._make_group_result(10, 10),
                "2": self._make_group_result(10, 10),
            },
            subtask_dependencies={"2": ["1"]},
            group_scorer="oioioi.programs.utils.sum_group_scorer",
        )
        result = apply_subtask_dependencies(env)
        # sum would give 10+10=20 but original is 10; clamp keeps it at 10
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(10),
        )
        self.assertFalse(result["groups_affected_by_dependency"]["2"]["affected"])

    def test_missing_prereq_group_no_crash(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={"2a": self._make_test("2", order=0)},
            test_results={"2a": self._make_result(20, 20, order=0)},
            group_results={"2": self._make_group_result(20, 20)},
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(20),
        )
        self.assertFalse(result["groups_affected_by_dependency"]["2"]["affected"])

    def test_dependent_group_not_in_results(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={"1a": self._make_test("1", order=0)},
            test_results={"1a": self._make_result(10, 10, order=0)},
            group_results={"1": self._make_group_result(10, 10)},
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertNotIn("2", result.get("groups_affected_by_dependency", {}))

    def test_none_score_acm_skipped(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(None, None, order=0),
                "2a": self._make_result(None, None, order=0),
            },
            group_results={
                "1": self._make_group_result(None, None),
                "2": self._make_group_result(None, None),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertNotIn("2", result.get("groups_affected_by_dependency", {}))

    def test_compilation_error_skips(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = {
            "compilation_result": "CE",
            "subtask_dependencies": {"2": ["1"]},
        }
        result = apply_subtask_dependencies(env)
        self.assertNotIn("groups_affected_by_dependency", result)

    def test_prereqs_tracked_correctly(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
                "3a": self._make_test("3", order=0),
            },
            test_results={
                "1a": self._make_result(10, 10, order=0),
                "2a": self._make_result(10, 10, order=0),
                "3a": self._make_result(10, 10, order=0),
            },
            group_results={
                "1": self._make_group_result(10, 10),
                "2": self._make_group_result(10, 10),
                "3": self._make_group_result(10, 10),
            },
            subtask_dependencies={"2": ["1"], "3": ["1", "2"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertEqual(result["groups_affected_by_dependency"]["2"]["prereqs"], ["1"])
        self.assertEqual(result["groups_affected_by_dependency"]["3"]["prereqs"], ["1", "2"])

    def test_independent_groups_unaffected(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
            },
            test_results={
                "1a": self._make_result(5, 10, status="WA", order=0),
                "2a": self._make_result(10, 10, order=0),
            },
            group_results={
                "1": self._make_group_result(5, 10, status="WA"),
                "2": self._make_group_result(10, 10),
            },
            subtask_dependencies={"2": ["1"]},
        )
        result = apply_subtask_dependencies(env)
        self.assertNotIn("1", result["groups_affected_by_dependency"])

    def test_chain_dependencies_use_original_scores(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={
                "1a": self._make_test("1", order=0),
                "2a": self._make_test("2", order=0),
                "3a": self._make_test("3", order=0),
            },
            test_results={
                "1a": self._make_result(5, 10, status="WA", order=0),
                "2a": self._make_result(10, 10, order=0),
                "3a": self._make_result(10, 10, order=0),
            },
            group_results={
                "1": self._make_group_result(5, 10, status="WA"),
                "2": self._make_group_result(10, 10),
                "3": self._make_group_result(10, 10),
            },
            subtask_dependencies={"2": ["1"], "3": ["2"]},
        )
        result = apply_subtask_dependencies(env)
        # Group 2: combined with 1a (5/10), min = 5 → affected
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(5),
        )
        # Group 3: uses original test results of group 2 (10/10), not adjusted score
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["3"]["score"]),
            IntegerScore(10),
        )
        self.assertFalse(result["groups_affected_by_dependency"]["3"]["affected"])

    def test_empty_prereqs_list_noop(self):
        from oioioi.programs.handlers import apply_subtask_dependencies

        env = self._make_env(
            tests={"2a": self._make_test("2", order=0)},
            test_results={"2a": self._make_result(20, 20, order=0)},
            group_results={"2": self._make_group_result(20, 20)},
            subtask_dependencies={"2": []},
        )
        result = apply_subtask_dependencies(env)
        self.assertEqual(
            ScoreValue.deserialize(result["group_results"]["2"]["score"]),
            IntegerScore(20),
        )
        self.assertFalse(result["groups_affected_by_dependency"]["2"]["affected"])
