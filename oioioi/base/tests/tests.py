import contextlib
import json
import logging
import os.path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from datetime import UTC, datetime  # pylint: disable=E0611
from importlib import import_module, reload
from unittest.mock import ANY, patch

import pytest
from captcha.models import CaptchaStore
from django.conf import settings
from django.contrib.auth import REDIRECT_FIELD_NAME, authenticate, get_user
from django.contrib.auth.models import AnonymousUser, User
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile, TemporaryUploadedFile
from django.core.handlers.wsgi import WSGIRequest
from django.core.management import call_command
from django.forms import ValidationError
from django.forms.fields import CharField, IntegerField
from django.http import HttpResponse, HttpResponseRedirect
from django.template import Context, Template
from django.template.response import TemplateResponse
from django.test.client import RequestFactory
from django.test.utils import override_settings
from django.urls import clear_url_caches, reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from oioioi.base import utils
from oioioi.base.fields import DottedNameField, EnumField, EnumRegistry
from oioioi.base.main_page import register_main_page_view, unregister_main_page_view
from oioioi.base.management.commands import import_users
from oioioi.base.menu import (
    MenuRegistry,
    OrderedRegistry,
    menu_registry,
    side_pane_menus_registry,
)
from oioioi.base.middleware import UserInfoInErrorMessage
from oioioi.base.notification import NotificationHandler
from oioioi.base.permissions import (
    Condition,
    RequestBasedCondition,
    enforce_condition,
    is_superuser,
    make_condition,
    make_request_condition,
)
from oioioi.base.tests import FakeTimeMiddleware, TestCase, fake_time, parametrize
from oioioi.base.utils import (
    RegisteredSubclassesBase,
    _parents_are_packages,
    archive,
    split_extension,
    strip_num_or_hash,
)
from oioioi.base.utils.execute import ExecuteError, execute
from oioioi.base.widgets import AceEditorWidget
from oioioi.contests.models import Contest
from oioioi.contests.utils import is_contest_admin
from oioioi.szkopul.views import main_page_view as szkopul_main_page
from oioioi.welcomepage.views import welcome_page_view

if not getattr(settings, "TESTS", False):
    print(
        "The tests are not using the required test settings from test_settings.py.",
        file=sys.stderr,
    )
    print(
        "Make sure the tests are run using 'pytest' or 'DJANGO_SETTINGS_MODULE=oioioi.test_settings python manage.py test'.",
        file=sys.stderr,
    )
    sys.exit(1)

basedir = os.path.dirname(__file__)


@pytest.mark.usefixtures("require_migrations_flag")
class TestMigrations(TestCase):
    # This only works if pytest is ran with `--migrations`, which is the case
    # in github workflow files. Otherwise the test seemingly always passes.
    def test_missing_migrations(self):
        call_command("makemigrations", "--check")


class TestPermsTemplateTags(TestCase):
    fixtures = ("test_users",)

    def test_check_perms(self):
        admin = User.objects.get(username="test_admin")
        user = User.objects.get(username="test_user")
        template = Template('{% load check_perm %}{% check_perm "auth.add_user" for "whatever" as p %}{% if p %}yes{% endif %}')
        self.assertEqual(template.render(Context({"user": admin})), "yes")
        self.assertEqual(template.render(Context({"user": user})), "")


class TestAceEditorWidget(TestCase):
    def test_ace_assets_are_local(self):
        rendered = AceEditorWidget(attrs={}).render("code", "")

        self.assertIn("ace-builds/src-min-noconflict/ace.js", rendered)
        self.assertIn(
            "ace-builds/src-min-noconflict/ext-language_tools.js",
            rendered,
        )
        self.assertNotIn("cdnjs.cloudflare.com", rendered)


class TestIndex(TestCase):
    fixtures = ("test_users", "test_contest")

    def test_login(self):
        with self.assertNumQueriesLessThan(52):
            response = self.client.get("/", follow=True)
        self.assertNotContains(response, "test_user")
        self.assertTrue(self.client.login(username="test_user"))
        with self.assertNumQueriesLessThan(73):
            response = self.client.get("/", follow=True)
        self.assertContains(response, "test_user")
        login_url = reverse("login")
        with self.assertNumQueriesLessThan(50):
            response = self.client.get(login_url)
        self.assertEqual(302, response.status_code)
        with self.assertNumQueriesLessThan(50):
            response = self.client.get(login_url, {REDIRECT_FIELD_NAME: "/test"})
        self.assertEqual(302, response.status_code)
        self.assertTrue(response["Location"].endswith("/test"))

    def test_admin_login_redirect(self):
        response = self.client.get("/c/c/admin/login/?next=/admin/")
        self.assertRedirects(response, "/login/?next=%2Fadmin%2F", target_status_code=302)

    def test_logout(self):
        self.client.get("/", follow=True)
        logout_url = reverse("logout")
        response = self.client.get(logout_url)
        self.assertNotContains(response, "My submissions", status_code=405)
        self.assertContains(response, "OIOIOI", status_code=405)
        self.assertContains(response, "method is not allowed", status_code=405)
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.post(logout_url)
        self.assertEqual(302, response.status_code)

    def test_index(self):
        with self.assertNumQueriesLessThan(101):
            self.assertTrue(self.client.login(username="test_user"))
            response = self.client.get("/", follow=True)
            self.assertNotContains(response, "navbar-login")
            self.assertNotContains(response, "System Administration")
        with self.assertNumQueriesLessThan(89):
            self.assertTrue(self.client.login(username="test_admin"))
            response = self.client.get("/", follow=True)
            self.assertNotContains(response, "navbar-login")
            self.assertContains(response, "System Administration")

    def test_accounts_menu(self):
        response = self.client.get("/", follow=True)
        self.assertNotContains(response, "Change password")
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get("/", follow=True)
        self.assertContains(response, "Change password")


class TestIndexNoContest(TestCase):
    fixtures = ("test_users",)

    @override_settings(DEFAULT_GLOBAL_PORTAL_AS_MAIN_PAGE=False)
    def test_no_contest(self):
        unregister_main_page_view(welcome_page_view)
        unregister_main_page_view(szkopul_main_page)
        with self.assertNumQueriesLessThan(50):
            response = self.client.get("/")
            self.assertContains(response, "There are no contests available to logged out")
        with self.assertNumQueriesLessThan(50):
            self.assertTrue(self.client.login(username="test_admin"))
            response = self.client.get("/")
            self.assertContains(response, "This is a new OIOIOI installation")

        @register_main_page_view(order=100)
        def set_main_page_back(request):
            return szkopul_main_page(request)

    @override_settings(DEFAULT_GLOBAL_PORTAL_AS_MAIN_PAGE=False)
    def test_navbar_login(self):
        response = self.client.get("/")
        self.assertContains(response, "navbar-login")


class TestMainPage(TestCase):
    fixtures = ("test_users",)
    custom_templates = settings.TEMPLATES
    custom_templates[0]["DIRS"].append(os.path.join(basedir, "templates"))

    @override_settings(TEMPLATES=custom_templates)
    def test_custom_main_page(self):
        @register_main_page_view(order=0, condition=Condition(lambda request: False))
        def inaccessible(request):
            pass

        @register_main_page_view(order=1)
        def accessible(request):
            return TemplateResponse(request, "index.html")

        try:
            response = self.client.get("/")
            self.assertContains(response, "This is a test index template")
        finally:
            # Perform cleanup regardless of the test failure/success
            unregister_main_page_view(inaccessible)
            unregister_main_page_view(accessible)


class TestOrderedRegistry(TestCase):
    def test_ordered_registry(self):
        reg = OrderedRegistry()
        reg.register(1, 12)
        reg.register(3)
        reg.register(2, 3)
        reg.register(4)
        self.assertListEqual([2, 1, 3, 4], list(reg))
        reg.unregister(3)
        self.assertListEqual([2, 1, 4], list(reg))
        self.assertEqual(len(reg), 3)


class TestMenu(TestCase):
    fixtures = ["test_users", "test_contest", "test_icon"]

    def setUp(self):
        self.saved_menu = menu_registry._registry
        menu_registry._registry = []

    def tearDown(self):
        menu_registry._registry = self.saved_menu

    def _render_menu(self, user=None):
        if user is not None:
            self.assertTrue(self.client.login(username=user))
        return self.client.get(reverse("index"), follow=True).content.decode("utf-8")

    def test_menu(self):
        menu_registry.register("test2", "Test Menu Item 2", lambda request: "/test_menu_link2", order=2)
        menu_registry.register("test1", "Test Menu Item 1", lambda request: "/test_menu_link1", order=1)
        response = self._render_menu()
        self.assertIn("Test Menu Item 1", response)
        self.assertIn("Test Menu Item 2", response)
        self.assertIn("/test_menu_link1", response)
        self.assertIn("/test_menu_link2", response)
        self.assertLess(response.index("Test Menu Item 1"), response.index("Test Menu Item 2"))

    def test_is_contest_admin(self):
        admin = User.objects.get(username="test_admin")
        user = User.objects.get(username="test_user")
        menu_registry.register(
            "test",
            "Test Admin Menu",
            lambda request: "/test_admin_link",
            condition=is_contest_admin,
        )
        response = self._render_menu(user=admin)
        self.assertIn("test_admin_link", response)
        response = self._render_menu(user=user)
        self.assertNotIn("test_admin_link", response)

    def test_menu_item_attrs_escape(self):
        menu_registry.register(
            "test",
            "Test Menu",
            lambda request: "/test_link",
            attrs={"name<>'\"&": "value<>'\"&"},
        )
        menu_html = self._render_menu()

        # assertInHTML cannot be used, as we are checking whether special characters
        # are correctly escaped.
        self.assertIn(
            'name&lt;&gt;&#x27;&quot;&amp;="value&lt;&gt;&#x27;&quot;&amp;"',
            menu_html,
        )

    def test_side_menus_registry(self):
        admin = User.objects.get(username="test_admin")
        user = User.objects.get(username="test_user")
        old_keys = side_pane_menus_registry.keys
        old_items = side_pane_menus_registry.items
        side_pane_menus_registry.keys = []
        side_pane_menus_registry.items = []
        try:
            side_pane_menus_registry.register(menu_registry, order=200)
            admin_menu_registry = MenuRegistry("Admin Menu", is_superuser)
            side_pane_menus_registry.register(admin_menu_registry, order=100)

            menu_registry.register("test", "Test Menu Item", lambda request: "/test_menu_link", order=2)
            admin_menu_registry.register("test_admin", "Test Admin Item", lambda request: "/spam", order=100)

            response = self._render_menu(user=user)
            self.assertIn('class="contesticon"', response)
            self.assertNotIn("User Menu", response)
            self.assertNotIn("Admin Menu", response)

            response = self._render_menu(user=admin)
            self.assertIn('class="contesticon"', response)
            self.assertIn("User Menu", response)
            self.assertIn("Admin Menu", response)
            self.assertLess(response.index("Test Admin Item"), response.index("Test Menu Item"))
        finally:
            side_pane_menus_registry.keys = old_keys
            side_pane_menus_registry.items = old_items


class TestErrorHandlers(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        """Modify the client so that it follows to handler500 view on error,
        retaining cookies."""
        self._orig_handler = self.client.handler
        self._orig_get = self.client.get
        self._orig_login = self.client.login
        self._orig_logout = self.client.logout
        self._user = AnonymousUser()
        self._req = None

        def wrapped_handler500(request):
            from oioioi.base.views import handler500

            r = WSGIRequest(request)
            r.session = import_module(settings.SESSION_ENGINE).SessionStore()
            if self._user:
                r.user = self._user
            self._req = r
            res = handler500(r)
            res.wsgi_request = r
            return res

        def custom_get(*args, **kwargs):
            try:
                return self._orig_get(*args, **kwargs)
            except Exception:
                try:
                    print(self.client.handler)
                    self.client.handler = wrapped_handler500
                    resp = self._orig_get(*args, **kwargs)
                    resp.request = self._req
                    return resp
                finally:
                    self.client.handler = self._orig_handler

        def custom_logout(*args, **kwargs):
            self._orig_logout(*args, **kwargs)
            self._user = AnonymousUser()

        def custom_login(*args, **kwargs):
            ret = self._orig_login(*args, **kwargs)
            self._user = User.objects.get(**kwargs)
            return ret

        self.client.get = custom_get
        self.client.logout = custom_logout
        self.client.login = custom_login

    def ajax_get(self, url):
        return self.client.get(url, headers={"x-requested-with": "XMLHttpRequest"})

    def assertHtml(self, response, code):
        self.assertContains(response, "<html", status_code=code)
        self.assertIn("text/html", response["Content-type"])

    def assertPlain(self, response, code):
        self.assertNotContains(response, "<html", status_code=code)
        self.assertLess(len(response.content), 250)
        self.assertIn("text/plain", response["Content-type"])

    def test_ajax_errors(self):
        self.assertPlain(self.ajax_get("/nonexistant"), 404)
        self.assertPlain(self.ajax_get(reverse("force_permission_denied")), 403)
        self.assertPlain(self.ajax_get(reverse("force_error")), 500)

    def test_errors(self):
        self.assertHtml(self.client.get("/nonexistant"), 404)
        self.assertHtml(self.client.get(reverse("force_permission_denied")), 403)
        self.assertHtml(self.client.get(reverse("force_error")), 500)

    def test_user_in_500(self):
        from oioioi.base.views import ForcedError

        mid = UserInfoInErrorMessage(lambda request: HttpResponse())

        self.assertTrue(self.client.login(username="test_admin"))
        req = self.client.get(reverse("force_error")).request
        mid.process_exception(req, ForcedError())
        self.assertEqual(req.META["USERNAME"], "test_admin")
        self.assertEqual(req.META["IS_AUTHENTICATED"], "True")

        self.assertTrue(self.client.login(username="test_user"))
        req = self.client.get(reverse("force_error")).request
        mid.process_exception(req, ForcedError())
        self.assertEqual(req.META["USERNAME"], "test_user")
        self.assertEqual(req.META["IS_AUTHENTICATED"], "True")

        self.client.logout()
        req = self.client.get(reverse("force_error")).request
        mid.process_exception(req, ForcedError())
        self.assertEqual(req.META["IS_AUTHENTICATED"], "False")


class TestUtils(TestCase):
    def test_classinit(self):
        TestUtils.classinit_called_counter = 0
        try:

            class C(utils.ClassInitBase):
                @classmethod
                def __classinit__(cls):
                    TestUtils.classinit_called_counter += 1

            self.assertEqual(TestUtils.classinit_called_counter, 1)

            class _D(C):
                pass

            self.assertEqual(TestUtils.classinit_called_counter, 2)
        finally:
            del TestUtils.classinit_called_counter

    def test_registered_subclasses_meta(self):
        class C(utils.RegisteredSubclassesBase):
            abstract = True

        self.assertEqual(C.subclasses, [])

        class C1(C):
            pass

        self.assertIn(C1, C.subclasses)

        class C2(C1):
            pass

        self.assertIn(C2, C.subclasses)
        self.assertIn(C2, C1.subclasses)

        class D(utils.RegisteredSubclassesBase):
            pass

        self.assertEqual(D.subclasses, [D])
        self.assertEqual(len(C.subclasses), 2)

    def test_object_with_mixins(self):
        class Mixin1:
            name = "mixin1"
            has_mixin1 = True

        class Mixin2:
            name = "mixin2"

        class Mixin3:
            name = "mixin3"

        class Base(utils.ObjectWithMixins):
            mixins = [Mixin1]

        class Derived1(Base):
            mixins = [Mixin2]

        class Derived2(Base):
            mixins = [Mixin2]
            allow_too_late_mixins = True
            name = "derived2"

        class Derived3(Base):
            def __init__(self, foo):
                self.name = "derived3"
                self.foo = foo

        Derived3.mix_in(Mixin2)

        class Derived4(Base):
            name = "derived4"

        self.assertEqual(Base().name, "mixin1")
        self.assertEqual(Derived1().name, "mixin2")
        self.assertEqual(Derived2().name, "mixin2")
        self.assertEqual(Derived3(foo="bar").name, "derived3")
        self.assertTrue(Derived2().has_mixin1)
        self.assertEqual(Derived4().name, "derived4")

        Derived2.mix_in(Mixin3)
        with self.assertRaises(AssertionError):
            Derived1.mix_in(Mixin3)

    def test_mixins_mro(self):
        class Base(utils.ObjectWithMixins):
            name = "base"

            def foo(self):
                return "bar"

        class Mixin1:
            name = "mixin1"

            def foo(self):
                return "eggs"

        Base.mix_in(Mixin1)

        class Mixin2:
            name = "mixin2"

            def foo(self):
                return "spam"

        Base.mix_in(Mixin2)

        self.assertEqual(Base().name, "mixin1")
        self.assertEqual(Base().foo(), "eggs")

    def test_registered_with_mixing(self):
        class Base(utils.ObjectWithMixins, utils.RegisteredSubclassesBase):
            spam = "spam"

        class Derived(Base):
            derived = "spam"

        class BaseMixin:
            basemixin = "spam"

        class DerivedMixin:
            derivedmixin = "spam"

        Derived.mix_in(DerivedMixin)
        Base.mix_in(BaseMixin)

        self.assertEqual(Derived().derivedmixin, "spam")
        self.assertEqual(Derived().basemixin, "spam")
        with self.assertRaises(AttributeError):
            _none = Base().derivedmixin

        self.assertListEqual(Base.subclasses, [Base, Derived])
        self.assertListEqual(Derived.subclasses, [Derived])

    def test_utils_dont_need_settings(self):
        subprocess_env = os.environ.copy()
        subprocess_env.pop("DJANGO_SETTINGS_MODULE", None)
        subprocess_code = """
import sys
import oioioi.base.utils
if 'oioioi.default_settings' in sys.modules:
    sys.exit(1)
else:
    sys.exit(0)"""
        ret = subprocess.call([sys.executable, "-c", subprocess_code], env=subprocess_env)
        self.assertEqual(ret, 0)


class TestAllWithPrefix(TestCase):
    def test_all_with_prefix(self):
        t = Template("{% load all_with_prefix %}{% all_with_prefix a_ %}")
        context = Context({"a_foo": "foo", "a_bar": "bar", "b_baz": "baz"})
        rendered = t.render(context)
        self.assertIn("foo", rendered)
        self.assertIn("bar", rendered)
        self.assertNotIn("baz", rendered)


class TestDottedFieldClass(RegisteredSubclassesBase):
    modules_with_subclasses = ["tests.test_dotted_field_classes"]
    abstract = True


class TestDottedFieldSubclass(TestDottedFieldClass):
    description = "Description"


class TestFields(TestCase):
    def test_dotted_name_field(self):
        field = DottedNameField("oioioi.base.tests.tests.TestDottedFieldClass")
        field.validate("oioioi.base.tests.tests.TestDottedFieldSubclass", None)
        with self.assertRaises(ValidationError):
            field.validate("something.stupid", None)
        with self.assertRaises(ValidationError):
            field.validate("oioioi.base.tests.tests.TestDottedFieldClass", None)
        self.assertEqual(
            list(field.get_choices(include_blank=False)),
            [
                (
                    "oioioi.base.tests.tests.TestDottedFieldSubclass",
                    TestDottedFieldSubclass.description,
                )
            ],
        )

    def test_dotted_name_field_module_loading(self):
        if "oioioi.base.tests.test_dotted_field_classes" in sys.modules:
            # Well, it must have been already loaded by
            # TestDottedFieldClass.load_subclasses...
            return
        TestDottedFieldClass.load_subclasses()
        self.assertIn("oioioi.base.tests.test_dotted_field_classes", sys.modules)

    def test_load_subclasses_skips_plain_modules(self):
        # oioioi.questions.tests is a plain module, so it cannot contain
        # tests.test_dotted_field_classes and must not be executed.
        self.assertTrue(_parents_are_packages("oioioi.base.tests.test_dotted_field_classes", "oioioi.base"))
        self.assertTrue(_parents_are_packages("oioioi.contests.controllers", "oioioi.contests"))
        self.assertFalse(_parents_are_packages("oioioi.questions.tests.test_dotted_field_classes", "oioioi.questions"))
        self.assertFalse(_parents_are_packages("oioioi.questions.nonexistent.module", "oioioi.questions"))


class TestEnumField(TestCase):
    def setUp(self):
        self.registry = EnumRegistry()
        self.registry.register("OK", "OK")
        self.registry.register("OK", "Should be ignored (duplicate)")
        self.registry.register("ERR", "Error")

    def test_basic_usage(self):
        field = EnumField(self.registry)
        self.assertEqual(sorted(field.choices), [("ERR", "Error"), ("OK", "OK")])
        with self.assertRaises(ValidationError):
            field.validate("FOO", None)

    def test_serialization(self):
        """Test if choices aren't serialized by migration."""
        first_field = EnumField(self.registry)
        first_serialized = first_field.deconstruct()

        self.registry.register("MAYBE", "You tell me if it's wrong or not")
        second_field = EnumField(self.registry)
        second_serialized = second_field.deconstruct()

        self.assertEqual(first_serialized, second_serialized)


class TestExecute(TestCase):
    def test_echo(self):
        self.assertEqual(b"foo\n", execute("echo foo"))

    def test_echo_with_list_command(self):
        self.assertEqual(b"-n test\n", execute(["echo", "-n test"]))

    def test_cat_with_string_input(self):
        input_text = b"hello there!"
        output_text = execute("cat", stdin=input_text)
        self.assertEqual(input_text, output_text)

    def test_error(self):
        with self.assertRaises(ExecuteError):
            execute("exit 12")  # random error code

    def test_ignored_error(self):
        execute("exit 12", ignore_errors=True)

    def test_ignored_error_list(self):
        execute("exit 12", errors_to_ignore=(12, 15, 16))
        execute("exit 15", errors_to_ignore=(12, 15, 16))
        with self.assertRaises(ExecuteError):
            execute("return 14")

    def test_line_splitting(self):
        self.assertListEqual([b"foo", b"lol"], execute('echo "foo\nlol"', split_lines=True))

    def test_env(self):
        self.assertEqual(b"bar\n", execute("echo $foo", env={"foo": "bar"}))

    def test_cwd(self):
        self.assertEqual(
            execute(["cat", os.path.basename(__file__)], cwd=os.path.dirname(__file__)),
            open(__file__, "rb").read(),
        )


class TestMisc(TestCase):
    def test_reload_settings_for_coverage(self):
        import oioioi.test_settings

        reload(oioioi.test_settings)
        import oioioi.default_settings

        reload(oioioi.default_settings)

    def test_uploaded_file_name(self):
        tmp_file = TemporaryUploadedFile("whatever", "application/octet-stream", 0, "utf-8")
        with utils.uploaded_file_name(tmp_file) as name:
            self.assertEqual(name, tmp_file.file.name)
        mem_file = SimpleUploadedFile("whatever", b"hello42")
        with utils.uploaded_file_name(mem_file) as name:
            self.assertTrue(name.endswith("whatever"))
            self.assertEqual(open(name, "rb").read(), b"hello42")
        self.assertFalse(os.path.exists(name))

    def test_uploaded_file_name_cleanup_on_exception(self):
        # Keep a reference to the temporary file, so that garbage collection
        # can't close it in place of uploaded_file_name.
        created_files = []
        named_temporary_file = tempfile.NamedTemporaryFile

        def tracking_named_temporary_file(*args, **kwargs):
            f = named_temporary_file(*args, **kwargs)
            created_files.append(f)
            self.addCleanup(f.close)
            return f

        mem_file = SimpleUploadedFile("whatever", b"hello42")
        with patch.object(tempfile, "NamedTemporaryFile", tracking_named_temporary_file):
            with self.assertRaises(RuntimeError), utils.uploaded_file_name(mem_file) as name:
                self.assertTrue(os.path.exists(name))
                raise RuntimeError
        self.assertTrue(created_files[0].closed)
        self.assertFalse(os.path.exists(name))

    def test_fake_time_cleanup_on_exception(self):
        timestamp = datetime(2012, 7, 31, 20, 27, 58, tzinfo=UTC)
        with self.assertRaises(RuntimeError), fake_time(timestamp):
            self.assertEqual(FakeTimeMiddleware._fake_timestamp.value, timestamp)
            raise RuntimeError
        self.assertFalse(hasattr(FakeTimeMiddleware._fake_timestamp, "value"))

    def test_make_html_links(self):
        test = [("url1", "name1"), ("url2", "name2"), ("url3", "name3", "POST")]
        links = utils.make_html_links(test)
        self.assertEqual(len(links.split(" | ")), 3)
        self.assertIn("url1", links)
        self.assertIn("name1", links)
        self.assertIn("url2", links)
        self.assertIn("name2", links)
        self.assertIn('href="#"', links)
        self.assertIn('data-post-url="url3"', links)
        self.assertIn("name3", links)


class TestRegistration(TestCase):
    def test_registration_form_fields(self):
        captcha_count = CaptchaStore.objects.count()
        self.assertEqual(captcha_count, 0)
        response = self.client.get(reverse("sign-up"))
        captcha_count = CaptchaStore.objects.count()
        self.assertEqual(captcha_count, 1)
        form = response.context["form"]
        self.assertIn("first_name", form.fields)
        self.assertIn("last_name", form.fields)

    def _reload_urlconf(self):
        import oioioi.base.registration_backend

        reload(oioioi.base.registration_backend)
        import oioioi.urls

        reload(oioioi.urls)
        clear_url_caches()

    def _register_user(self, terms_accepted=True, pass_captcha=True):
        self.client.get(reverse("sign-up"))
        captcha_count = CaptchaStore.objects.count()
        self.assertEqual(captcha_count, 1)
        captcha = CaptchaStore.objects.all()[0]
        if not pass_captcha:
            captcha.response += "z"
        return self.client.post(
            reverse("sign-up"),
            {
                "username": "test_foo",
                "first_name": "Foo",
                "last_name": "Bar",
                "email": "foo@bar.com",
                "password1": "xxx",
                "password2": "xxx",
                "terms_accepted": terms_accepted,
                "captcha_0": captcha.hashkey,
                "captcha_1": captcha.response,
            },
            follow=True,
        )

    def _assert_user_active(self):
        user = User.objects.get(username="test_foo")
        self.assertTrue(user.is_active)
        self.assertEqual(user.first_name, "Foo")
        self.assertEqual(user.last_name, "Bar")
        self.assertTrue(user.consents.terms_accepted)

    @override_settings(SEND_USER_ACTIVATION_EMAIL=True)
    def test_registration_with_activation_email(self):
        self._register_user()
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        del mail.outbox[:]
        self.assertEqual(list(message.to), ["foo@bar.com"])
        url = re.search("^http://[^/]*(/.*)$", message.body, re.M).group(1)
        self.client.get(url)
        self._assert_user_active()

    @override_settings(SEND_USER_ACTIVATION_EMAIL=False)
    def test_registration_without_activation_email(self):
        self._register_user()
        self._assert_user_active()

    @override_settings(SEND_USER_ACTIVATION_EMAIL=False)
    def test_registration_terms_not_accepted(self):
        self._register_user(terms_accepted=False)
        self.assertEqual(User.objects.filter(username="test_foo").count(), 0)

    @override_settings(SEND_USER_ACTIVATION_EMAIL=False)
    def test_registration_captcha_not_passed(self):
        self._register_user(pass_captcha=False)
        self.assertEqual(User.objects.filter(username="test_foo").count(), 0)

    @override_settings(SEND_USER_ACTIVATION_EMAIL=False)
    def test_registration_complete_text_no_email(self):
        self._reload_urlconf()
        resp = self._register_user()
        self.assertNotContains(resp, "e-mail")

    @override_settings(SEND_USER_ACTIVATION_EMAIL=True)
    def test_registration_complete_text_with_email(self):
        self._reload_urlconf()
        resp = self._register_user()
        self.assertContains(resp, "e-mail")


class TestArchive(TestCase):
    good_files = ["archive.tgz", "archive.zip"]
    bad_files = ["archive-with-symlink.tgz", "archive-with-hardlink.tgz"]
    base_dir = os.path.join(os.path.dirname(__file__), "files")

    def test_archive(self):
        tmpdir = tempfile.mkdtemp()
        a = os.path.join(tmpdir, "a")
        b = os.path.join(tmpdir, "b")
        try:
            for good_file in self.good_files:
                filename = os.path.join(self.base_dir, good_file)
                archive.extract(filename, tmpdir)
                self.assertTrue(os.path.exists(a))
                self.assertTrue(os.path.exists(b))
                self.assertEqual(open(a, "rb").read().strip(), b"foo")
                self.assertEqual(open(b, "rb").read().strip(), b"bar")
                os.unlink(a)
                os.unlink(b)
                self.assertEqual(archive.Archive(filename).filenames(), ["a", "b"])
            for bad_file in self.bad_files:
                with self.assertRaises(archive.UnsafeArchive):
                    archive.extract(os.path.join(self.base_dir, bad_file), tmpdir)
        finally:
            shutil.rmtree(tmpdir)

    def test_member_in_sibling_directory_with_common_prefix(self):
        tmpdir = tempfile.mkdtemp()
        try:
            target = os.path.join(tmpdir, "target")
            os.mkdir(target)
            zip_path = os.path.join(tmpdir, "sibling.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../targetX/f", "foo")
            with self.assertRaises(archive.UnsafeArchive):
                archive.extract(zip_path, target)
        finally:
            shutil.rmtree(tmpdir)

    def test_size_calc(self):
        for good_file, expected_size in zip(self.good_files, (8, 8), strict=False):
            filename = os.path.join(self.base_dir, good_file)
            self.assertEqual(archive.Archive(filename).extracted_size(), expected_size)


class TestAdmin(TestCase):
    fixtures = ["test_users"]

    def test_admin_delete(self):
        self.assertTrue(self.client.login(username="test_admin"))
        user = User.objects.get(username="test_user")
        url = reverse("oioioiadmin:auth_user_delete", args=(user.id,))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "User: test_user")
        self.assertContains(response, "well")
        response = self.client.post(url, {"post": "yes"}, follow=True)
        self.assertContains(response, "was deleted successfully")
        self.assertEqual(User.objects.filter(username="test_user").count(), 0)

    def test_import_users(self):
        user_count_before = User.objects.count()
        filename = os.path.join(basedir, "files", "users.csv")
        manager = import_users.Command()
        manager.run_from_argv(["manage.py", "import_users", filename])

        self.assertEqual(User.objects.count(), user_count_before + 2)
        user4 = authenticate(None, username="test_user4", password="spam")
        self.assertEqual(user4.first_name, "Test")
        self.assertEqual(user4.last_name, "User 4")
        self.assertEqual(user4.email, "test_user4@example.com")

        self.assertFalse(User.objects.filter(username="username").exists())


class TestBaseViews(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        self.username = "test_user"
        self.user = User.objects.get(username=self.username)

        # Unchanged user data.
        self.first_name = self.user.first_name
        self.last_name = self.user.last_name
        self.email = self.user.email
        self.data = {
            "username": self.username,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "email": self.email,
            "terms_accepted": True,
        }

        self.password = "pass"
        self.user.set_password(self.password)
        self.user.save()

        self.assertTrue(self.client.login(username=self.username))
        self.url_edit_profile = reverse("edit_profile")

    def test_edit_profile_view(self):
        response = self.client.get(self.url_edit_profile)
        self.assertIn("registration/registration_form.html", [t.name for t in response.templates])
        self.assertEqual(response.context["form"].instance, self.user)
        # Changing name is allowed without password.
        self.data["first_name"] = "fn"
        self.data["last_name"] = "ln"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)
        user = User.objects.get(username=self.username)
        self.assertEqual(user.first_name, "fn")
        self.assertEqual(user.last_name, "ln")

    def test_edit_email(self):
        # Trying to use incorrect email.
        self.data["email"] = "a@a"
        self.data["first_name"] = "fn_new"
        self.data["last_name"] = "ln_new"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)
        self.assertContains(response, "Enter a valid email address.")

        # Trying to change email without password.
        self.data["email"] = "new@mail.com"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)
        self.assertContains(response, "Password incorrect.")
        # User data should not change.
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, self.email)
        self.assertEqual(self.user.first_name, self.first_name)
        self.assertEqual(self.user.last_name, self.last_name)

        # Trying to change email with wrong password.
        self.data["confirm_password"] = "not-the-password"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)
        self.assertContains(response, "Password incorrect.")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, self.email)
        self.assertEqual(self.user.first_name, self.first_name)
        self.assertEqual(self.user.last_name, self.last_name)

        # Changing email with correct password.
        self.data["confirm_password"] = self.password
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)
        self.user.refresh_from_db()

        # Changing user data succeeded.
        self.assertEqual(self.user.email, "new@mail.com")
        self.assertEqual(self.user.first_name, "fn_new")
        self.assertEqual(self.user.last_name, "ln_new")

    def test_terms_not_accepted(self):
        self.data["terms_accepted"] = False

        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the terms are still accepted
        self.assertTrue(self.user.consents.terms_accepted)
        # and that the user sees an error
        self.assertContains(response, "field is required")

        self.data.pop("terms_accepted")
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the terms are still accepted
        self.assertTrue(self.user.consents.terms_accepted)
        # and that the user sees an error
        self.assertContains(response, "field is required")

    def test_username_change_attempt(self):
        self.data["username"] = "changed_user"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username="changed_user").count(), 0)
        self.assertEqual(User.objects.filter(username=self.username).count(), 1)

    def test_unicode_wrong_first_name(self):
        self.data["first_name"] = "wrong_unicode_\U0001f923"
        self.data["last_name"] = "new_last"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the name is not changed
        self.assertEqual(self.user.first_name, self.first_name)
        self.assertEqual(self.user.last_name, self.last_name)

    def test_unicode_wrong_last_name(self):
        self.data["first_name"] = "new_first"
        self.data["last_name"] = "wrong_unicode_\U0001f923"
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the name is not changed
        self.assertEqual(self.user.first_name, self.first_name)
        self.assertEqual(self.user.last_name, self.last_name)

    def test_names_with_valid_spaces(self):
        self.data["first_name"] = ("Jan Maria",)
        self.data["last_name"] = ("Le Guien",)
        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Jan Maria")
        self.assertEqual(self.user.last_name, "Le Guien")

    def test_names_with_invalid_spaces(self):
        self.data["first_name"] = "\u00a0Jan"

        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the name is either not changed or truncated
        self.assertIn(self.user.first_name, [self.first_name, "Jan"])

        self.data["first_name"] = "Jan\u2003"

        response = self.client.post(self.url_edit_profile, self.data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        # Check that the name is either not changed or truncated
        self.assertIn(self.user.first_name, [self.first_name, "Jan"])

    def test_profile_dynamic_fields(self):
        from oioioi.base.models import PreferencesSaved
        from oioioi.base.preferences import PreferencesFactory

        self.client.logout()

        def callback_func(sender, **kwargs):
            self.assertEqual(sender.cleaned_data["dog"], "Janusz")
            self.assertEqual(sender.cleaned_data["answer"], 42)

        try:
            PreferencesFactory.add_field("dog", CharField, lambda n, u: "Andrzej", label="Doggy")
            PreferencesFactory.add_field(
                "answer",
                IntegerField,
                lambda n, u: 72,
                label="The answer to everything",
            )
            PreferencesSaved.connect(callback_func)

            self.assertTrue(self.client.login(username=self.username))

            response = self.client.get(self.url_edit_profile)

            for text in ["Doggy", "Andrzej", "72", "The answer to everything"]:
                self.assertContains(response, text)

            self.data.update(
                {
                    "first_name": "fn",
                    "last_name": "ln",
                    "dog": "Janusz",
                    "answer": "42",
                }
            )

            self.client.post(self.url_edit_profile, self.data, follow=True)
            # callback_func should be called already
        finally:
            PreferencesSaved.disconnect(callback_func)
            PreferencesFactory.remove_field("dog")
            PreferencesFactory.remove_field("answer")


class TestBackendMiddleware(TestCase):
    fixtures = ["test_users"]

    @override_settings(DEFAULT_GLOBAL_PORTAL_AS_MAIN_PAGE=False)
    def test_backend_middleware(self):
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(reverse("index"))
        self.assertEqual("test_user", response.context["user"].username)
        self.assertEqual(
            "oioioi.base.tests.IgnorePasswordAuthBackend",
            response.context["user"].backend,
        )


class TestNotifications(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        # The RabbitMQ connection is kept per thread and connection attempts
        # are rate-limited per process, so start every test from a clean state.
        for patcher in (
            patch("oioioi.base.notification.thread_data", threading.local()),
            patch.object(NotificationHandler, "last_connection_check", 0),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = User.objects.get(username="test_user")

    def test_notification_registration(self):
        flags = {}
        flags["got_notification"] = False

        def notification_function(arguments):
            message = "Test"
            message_arguments = {}
            user = User.objects.get(username="test_user")
            NotificationHandler.send_notification(user, "test_notification", message, message_arguments)
            flags["got_notification"] = True

        NotificationHandler.register_notification("test_notification", notification_function)
        logger = logging.getLogger("oioioi")
        logger.info("Test notification", extra={"notification": "test_notification"})
        self.assertTrue(flags["got_notification"])

    @override_settings(NOTIFICATIONS_SERVER_ENABLED=False)
    @patch("oioioi.base.notification.BlockingConnection")
    def test_no_connection_when_server_disabled(self, connection_mock):
        NotificationHandler.send_notification(self.user, "test_notification", "Test", {})
        connection_mock.assert_not_called()

    @override_settings(NOTIFICATIONS_SERVER_ENABLED=True)
    @patch("oioioi.base.notification.BlockingConnection")
    def test_notification_sent_when_server_enabled(self, connection_mock):
        NotificationHandler.send_notification(self.user, "test_notification", "Test", {"details": "Details"})
        connection_mock.assert_called_once()
        channel = connection_mock.return_value.channel.return_value
        queue_name = f"_notifs_{self.user.pk}"
        channel.queue_declare.assert_called_once_with(queue=queue_name, durable=True)
        channel.basic_publish.assert_called_once_with(exchange="", routing_key=queue_name, body=ANY)
        message = json.loads(channel.basic_publish.call_args.kwargs["body"])
        self.assertEqual(message["type"], "test_notification")
        self.assertEqual(message["message"], "Test")
        self.assertEqual(message["details"], "Details")

    @patch("oioioi.base.notification.BlockingConnection")
    def test_open_connection_not_used_when_server_disabled(self, connection_mock):
        channel = connection_mock.return_value.channel.return_value
        with override_settings(NOTIFICATIONS_SERVER_ENABLED=True):
            NotificationHandler.send_notification(self.user, "test_notification", "Test", {})
        with override_settings(NOTIFICATIONS_SERVER_ENABLED=False):
            NotificationHandler.send_notification(self.user, "test_notification", "Test", {})
        channel.basic_publish.assert_called_once()


class TestCondition(TestCase):
    fixtures = ["test_users"]

    def _fake_request_factory(self):
        factory = RequestFactory()

        def get_request():
            request = factory.request()
            request.user = AnonymousUser()
            return request

        return get_request

    def setUp(self):
        self.alwaysTrue = Condition(lambda x: True)
        self.alwaysFalse = Condition(lambda x: False)
        self.returnArg = Condition(lambda x: x)
        self.factory = self._fake_request_factory()

    def test_and_operator(self):
        true_and_true = self.alwaysTrue & self.alwaysTrue
        true_and_false = self.alwaysTrue & self.alwaysFalse
        true_and_arg = self.alwaysTrue & self.returnArg

        self.assertTrue(true_and_true(1))
        self.assertFalse(true_and_false(1))
        self.assertTrue(true_and_arg(True))
        self.assertFalse(true_and_arg(False))

    def test_or_operator(self):
        true_or_true = self.alwaysTrue | self.alwaysTrue
        true_or_false = self.alwaysTrue | self.alwaysFalse
        false_or_arg = self.alwaysFalse | self.returnArg

        self.assertTrue(true_or_true(1))
        self.assertTrue(true_or_false(1))
        self.assertTrue(false_or_arg(True))
        self.assertFalse(false_or_arg(False))

    def test_inverse_operator(self):
        not_true = ~self.alwaysTrue
        not_false = ~self.alwaysFalse
        not_arg = ~self.returnArg

        self.assertFalse(not_true(1))
        self.assertTrue(not_false(1))
        self.assertTrue(not_arg(False))
        self.assertFalse(not_arg(True))

    def test_make_condition(self):
        @make_condition()
        def otherReturnArg(arg):
            return arg

        self.assertTrue(isinstance(otherReturnArg, Condition))
        self.assertTrue(otherReturnArg(True))
        self.assertFalse(otherReturnArg(False))

    def test_request_condition(self):
        @make_request_condition
        def requestReturnArg(request):
            return request

        self.assertTrue(isinstance(requestReturnArg, RequestBasedCondition))
        self.assertTrue(requestReturnArg(True))
        self.assertFalse(requestReturnArg(False))
        # Test not throwing exception with too many arguments
        self.assertTrue(requestReturnArg(True, 1))

    def test_enforce_condition_success(self):
        @enforce_condition(self.alwaysTrue)
        def example_view(request):
            return 314

        self.assertEqual(314, example_view(1))

    def test_enforce_condition_failure_with_template(self):
        # pylint: disable=assignment-from-no-return
        @enforce_condition(self.alwaysFalse, "base.html")
        def example_view(request):
            pass

        res = example_view(1)
        self.assertTrue(isinstance(res, TemplateResponse))

    def test_enforce_condition_failure_without_template(self):
        # pylint: disable=assignment-from-no-return
        @enforce_condition(self.alwaysFalse)
        def example_view(request):
            pass

        request = self.factory()
        res = example_view(request)
        self.assertTrue(isinstance(res, HttpResponseRedirect))

    def test_enforce_failing_condition_without_require_login(self):
        @enforce_condition(self.alwaysFalse, login_redirect=False)
        def example_view(request):
            pass

        request = self.factory()
        with self.assertRaises(PermissionDenied):
            example_view(request)

    def test_enforce_passing_condition_without_require_login(self):
        @enforce_condition(self.alwaysTrue, login_redirect=False)
        def example_view(request):
            return 314

        request = self.factory()
        self.assertEqual(314, example_view(request))


class TestLoginChange(TestCase):
    fixtures = ["test_users", "test_contest"]

    def setUp(self):
        self.invalid_logins = ["#", "p@n", " user", "user\xc4\x99"]
        self.valid_logins = ["test_user", "user", "uSeR", "U__4"]
        self.user = User.objects.get(username="test_user")
        self.assertTrue(self.client.login(username=self.user.username))
        self.client.get("/", follow=True)
        self.url_index = reverse("index")
        self.url_edit_profile = reverse("edit_profile")

    def test_message(self):
        for value in self.invalid_logins:
            self.user.username = value
            self.user.save()

            response = self.client.get(self.url_index, follow=True)
            self.assertContains(response, "contains forbidden characters")

        for value in self.valid_logins:
            self.user.username = value
            self.user.save()

            response = self.client.get(self.url_index, follow=True)
            self.assertNotContains(response, "contains forbidden characters")

    def test_message_escapes_user_data(self):
        self.user.username = "<b>login</b>"
        self.user.first_name = "<i>first</i>"
        self.user.save()

        response = self.client.get(self.url_index, follow=True)
        self.assertContains(response, "contains forbidden characters")
        self.assertContains(response, "&lt;b&gt;login&lt;/b&gt;")
        self.assertContains(response, "&lt;i&gt;first&lt;/i&gt;")
        self.assertNotContains(response, "<b>login</b>")
        self.assertNotContains(response, "<i>first</i>")
        self.assertContains(response, f"href='{self.url_edit_profile}'")

    def test_can_change_login_from_invalid(self):
        for value in self.invalid_logins:
            self.user.username = value
            self.user.save()

            response = self.client.get(self.url_edit_profile)
            # The html strings underneath may change with any django upgrade.
            self.assertContains(
                response,
                f'<input type="text" name="username" value="{value}" '
                'maxlength="150" class="form-control" required="" '
                'aria-describedby="id_username_helptext" id="id_username">',
                html=True,
            )

            self.client.post(
                self.url_edit_profile,
                {"username": "valid_user", "terms_accepted": True, "email": "test_user@example.com"},
                follow=True,
            )
            self.assertEqual(self.user.username, value)

            response = self.client.post(self.url_index, follow=True)
            self.assertNotContains(response, "contains not allowed characters")

            response = self.client.get(self.url_edit_profile)
            self.assertContains(
                response,
                '<input type="text" name="username" value="valid_user" '
                'maxlength="150" readonly="" class="form-control" required="" '
                'aria-describedby="id_username_helptext" id="id_username">',
                html=True,
            )

    def test_login_cannot_change_from_valid(self):
        for value in self.valid_logins:
            self.user.username = value
            self.user.save()

            response = self.client.get(self.url_edit_profile)
            self.assertContains(
                response,
                f'<input type="text" name="username" value="{value}" '
                'maxlength="150" readonly="" class="form-control" required="" '
                'aria-describedby="id_username_helptext" id="id_username">',
                html=True,
            )

            response = self.client.post(
                self.url_edit_profile,
                {"username": "valid_user", "terms_accepted": True},
                follow=True,
            )
            self.assertEqual(self.user.username, value)
            self.assertContains(response, "You cannot change your username.")

            response = self.client.get(self.url_index, follow=True)
            self.assertNotContains(response, "contains not allowed characters")

            response = self.client.get(self.url_edit_profile)
            self.assertNotContains(response, "valid_user")

    def test_failed_login_change(self):
        url_edit_profile = reverse("edit_profile")

        self.user.username = self.invalid_logins[0]
        self.user.save()

        for login in self.invalid_logins:
            self.client.post(url_edit_profile, {"username": login, "terms_accepted": True}, follow=True)
            self.assertEqual(self.user.username, self.invalid_logins[0])


class TestPreferences(TestCase):
    fixtures = ["test_users"]

    def test_language_preferences(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("edit_profile")
        response = self.client.get(url)
        data = {
            "username": "test_user",
            "first_name": "fn",
            "last_name": "ln",
            "email": "test_user@example.com",
            "terms_accepted": True,
            "preferred_language": "pl",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username="test_user").count(), 1)

        self.client.logout()
        self.assertTrue(self.client.login(username="test_user"))

        response = self.client.get("/")
        self.assertContains(response, "Edycja profilu")

    def test_programming_language_preferences(self):
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("edit_profile")
        response = self.client.get(url)
        self.assertContains(response, "Preferred programming language")
        self.assertNotContains(response, "Output-only")

        data = {
            "username": "test_user",
            "first_name": "fn",
            "last_name": "ln",
            "email": "test_user@example.com",
            "terms_accepted": True,
            "preferred_language": "",
            "programming_language": "C++",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)

        user = User.objects.get(username="test_user")
        self.assertEqual(user.userpreferences.programming_language, "C++")

        for invalid_language in ["Output-only", "Brainfuck"]:
            data["programming_language"] = invalid_language
            response = self.client.post(url, data, follow=True)
            self.assertEqual(response.status_code, 200)

            user.userpreferences.refresh_from_db()
            self.assertEqual(user.userpreferences.programming_language, "C++")

        # Preferences are not saved when the rest of the form is invalid.
        data.update({"programming_language": "Python", "email": "not-an-email"})
        response = self.client.post(url, data, follow=True)
        self.assertContains(response, "Enter a valid email address")
        user.userpreferences.refresh_from_db()
        self.assertEqual(user.userpreferences.programming_language, "C++")

    def test_registration_preferences(self):
        response = self.client.get(reverse("sign-up"))
        self.assertContains(response, "Preferred language")

        self.assertTrue(self.client.login(username="test_user"))
        url = reverse("edit_profile")
        response = self.client.get(url)
        data = {
            "username": "test_user",
            "first_name": "fn",
            "last_name": "ln",
            "email": "foo@bar.com",
            "terms_accepted": True,
            "preferred_language": "en",
        }
        response = self.client.post(url, data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.client.logout()

        response = self.client.get(reverse("sign-up"))
        self.assertContains(response, "Preferred language")


@override_settings(LANGUAGE_CODE="pl")
class TestTranslate(TestCase):
    def test_translate(self):
        get_data = {"query": "contest"}
        url = reverse("translate")
        response = self.client.get(url, get_data)
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "konkurs")


class TestFileUtils(TestCase):
    @parametrize(
        "filename",
        [
            "a.b.c.d.pdf",
            ".bashrc",
            ".a.conf",
            "/a/b/c/a2.cpp",
            "a.xml",
            "aaaaa...avi",
            "/a-b.png",
            "_ab_123.jpg",
            "abc.tar",
            "my_file",
        ],
    )
    def test_split_extension_matches_splitext(self, filename):
        self.assertEqual(split_extension(filename), os.path.splitext(filename))

    @parametrize(
        ("filename", "expected"),
        [
            ("test.tar.gz", ("test", ".tar.gz")),
            ("test.tar.xz", ("test", ".tar.xz")),
            ("/a/b/c/test.tar.bz2", ("/a/b/c/test", ".tar.bz2")),
            ("paczka.tar.gz", ("paczka", ".tar.gz")),
            ("data.tar.xz", ("data", ".tar.xz")),
            ("tar.tar.gz", ("tar", ".tar.gz")),
        ],
    )
    def test_split_extension_archives(self, filename, expected):
        self.assertEqual(split_extension(filename), expected)

    @parametrize(
        ("filename", "expected"),
        [
            ("abc_1.pdf", "abc.pdf"),
            ("abc_123.pdf", "abc.pdf"),
            ("abc_45HKmyT.pdf", "abc.pdf"),
            ("abc_1.tar.gz", "abc.tar.gz"),
            ("abc_45HKmyT.tar.gz", "abc.tar.gz"),
            ("abc.tar_1.gz", "abc.tar.gz"),
            ("abc.tar.gz", "abc.tar.gz"),
            ("/a/b/abc.tar.gz", "/a/b/abc.tar.gz"),
            ("my_file", "my_file"),
            ("a_1_2.pdf", "a_1.pdf"),
        ],
    )
    def test_strip_num_or_hash(self, filename, expected):
        self.assertEqual(strip_num_or_hash(filename), expected)


class TestParametrize(TestCase):
    @contextlib.contextmanager
    def assertRaisesAtClassCreation(self, exc_type, regex):
        # Before Python 3.12, errors from __set_name__ are wrapped in RuntimeError.
        with self.assertRaises(Exception) as cm:
            yield
        error = cm.exception.__cause__ or cm.exception
        self.assertIsInstance(error, exc_type)
        self.assertRegex(str(error), regex)

    def test_generates_one_method_per_case(self):
        class Example(TestCase):
            @parametrize(("a", "b"), [(1, 2), ("x.tar.gz", None)])
            def test_case(self, a, b):
                """Docstring."""
                self.calls.append((a, b))

        names = [name for name in dir(Example) if name.startswith("test_case")]
        self.assertEqual(names, ["test_case_0_1", "test_case_1_x_tar_gz"])
        self.assertEqual(Example.test_case_0_1.__doc__, "Docstring.")

        example = Example()
        example.calls = []
        example.test_case_0_1()
        example.test_case_1_x_tar_gz()
        self.assertEqual(example.calls, [(1, 2), ("x.tar.gz", None)])

    def test_single_argname_takes_plain_values(self):
        class Example(TestCase):
            @parametrize("a", [(1, 2), "b"])
            def test_case(self, a):
                self.calls.append(a)

        example = Example()
        example.calls = []
        example.test_case_0()
        example.test_case_1_b()
        self.assertEqual(example.calls, [(1, 2), "b"])

    def test_argnames_as_comma_separated_string(self):
        for argnames in ["a, b", " a ,b ", "a,b,"]:
            with self.subTest(argnames=argnames):

                class Example(TestCase):
                    @parametrize(argnames, [(1, 2)])
                    def test_case(self, a, b):
                        self.calls.append((a, b))

                example = Example()
                example.calls = []
                example.test_case_0_1()
                self.assertEqual(example.calls, [(1, 2)])

    def test_unstable_representations_use_index_only(self):
        class UnstableString(str):
            def __str__(self):
                raise AssertionError("Custom string representations must not be used in test names")

        values = [object(), {"a", "b", "c"}, lambda: None, UnstableString("text")]

        class Example(TestCase):
            @parametrize("value", values)
            def test_case(self, value):
                self.calls.append(value)

        names = [name for name in dir(Example) if name.startswith("test_case")]
        self.assertEqual(names, ["test_case_0", "test_case_1", "test_case_2", "test_case_3"])
        example = Example()
        example.calls = []
        for name in names:
            getattr(example, name)()
        self.assertEqual(example.calls, values)

    def test_builtin_scalars_keep_readable_suffixes(self):
        class Example(TestCase):
            @parametrize("value", ["a.tar.gz", b"bytes", 42, 1.5, True])
            def test_case(self, value):
                pass

        self.assertEqual(
            [name for name in dir(Example) if name.startswith("test_case")],
            ["test_case_0_a_tar_gz", "test_case_1_b_bytes", "test_case_2_42", "test_case_3_1_5", "test_case_4_True"],
        )

    def test_wrong_number_of_values_fails_at_class_creation(self):
        with self.assertRaisesAtClassCreation(ValueError, "has 1 values"):

            class Example(TestCase):
                @parametrize(("a", "b"), [(1,)])
                def test_case(self, a, b):
                    pass

    def test_generated_name_collision_fails_at_class_creation(self):
        with self.assertRaisesAtClassCreation(ValueError, "generated test name 'test_case_0_0' already exists"):

            class Example(TestCase):
                @parametrize("value", [0])
                def test_case(self, value):
                    pass

                def test_case_0_0(self):
                    pass

    def test_single_name_in_tuple_or_with_trailing_comma_takes_sequences(self):
        for argnames in ["a,", ("a",)]:
            with self.subTest(argnames=argnames):

                class Example(TestCase):
                    @parametrize(argnames, [(1,), ("x",)])
                    def test_case(self, a):
                        self.calls.append(a)

                example = Example()
                example.calls = []
                example.test_case_0_1()
                example.test_case_1_x()
                self.assertEqual(example.calls, [1, "x"])

    def test_plain_value_for_single_name_tuple_fails_at_class_creation(self):
        with self.assertRaisesAtClassCreation(TypeError, "expected a sequence of values"):

            class Example(TestCase):
                @parametrize(("a",), [1])
                def test_case(self, a):
                    pass

    def test_empty_values_give_a_skipped_test(self):
        class Example(TestCase):
            @parametrize(("a", "b"), [])
            def test_case(self, a, b):
                pass

        self.assertEqual([name for name in dir(Example) if name.startswith("test_case")], ["test_case"])
        self.assertTrue(Example.test_case.__unittest_skip__)
        self.assertEqual(Example.test_case.__unittest_skip_why__, "got empty parameter set for (a, b)")

    def test_no_names_repeats_the_test(self):
        for argnames in [(), ""]:
            with self.subTest(argnames=argnames):

                class Example(TestCase):
                    @parametrize(argnames, [(), ()])
                    def test_case(self):
                        self.calls += 1

                self.assertEqual([name for name in dir(Example) if name.startswith("test_case")], ["test_case_0", "test_case_1"])
                example = Example()
                example.calls = 0
                example.test_case_0()
                example.test_case_1()
                self.assertEqual(example.calls, 2)

    def test_keeps_function_attributes(self):
        # Decorators such as @pytest.mark.slow or @unittest.expectedFailure
        # store their data as attributes of the function.
        def tag(func):
            func.tag = "kept"
            return func

        class Example(TestCase):
            @parametrize("a", [1])
            @tag
            def test_case(self, a):
                pass

        self.assertEqual(Example.test_case_0_1.tag, "kept")


class TestUserDeactivationLogout(TestCase):
    fixtures = ["test_users", "test_contest"]

    def setUp(self):
        self.user = User.objects.get(username="test_user")
        self.profile_index = reverse("edit_profile")
        self.assertTrue(self.client.login(username=self.user.username))
        self.client.get(self.profile_index, follow=True)

    def assert_logged(self, logged=True):
        user = get_user(self.client)
        if logged:
            self.assertTrue(user.is_authenticated)
        else:
            self.assertFalse(user.is_authenticated)

    def test_invalidated_user_logout(self):
        self.assert_logged(True)

        self.user.is_active = False
        self.user.save()

        self.client.post(self.profile_index, follow=True)
        # At this point we should check if user is deactivated and log him out.
        self.assert_logged(False)


# Test for the API
@override_settings(LANGUAGE_CODE="en")
class TestObtainingAPIToken(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        self.user = User.objects.get(username="test_user")
        self.assertTrue(self.client.login(username=self.user.username))

    def test_api_token_view(self):
        self.assertRaises(Token.DoesNotExist, Token.objects.get, user=self.user)
        self.client.get(reverse("api_token"))
        self.assertRaises(Token.DoesNotExist, Token.objects.get, user=self.user)
        response = self.client.post(reverse("api_token"))
        token = Token.objects.get(user=self.user)
        self.assertContains(response, str(token))

    def test_api_token_regeneration(self):
        response = self.client.post(reverse("api_token"))
        self.assertContains(response, reverse("api_regenerate_key"))
        old_token = Token.objects.get(user=self.user)
        response = self.client.get(reverse("api_regenerate_key"))
        self.assertEqual(
            old_token,
            Token.objects.get(user=self.user),
            "Get request should not trigger token regeneration",
        )
        response = self.client.post(reverse("api_regenerate_key"))
        new_token = Token.objects.get(user=self.user)
        self.assertNotEqual(old_token, new_token)
        self.assertContains(response, "was regenerated")
        self.assertContains(response, str(new_token))
        self.assertNotContains(response, str(old_token))

    def test_api_token_regeneration_anonymous(self):
        self.client.logout()
        response = self.client.post(reverse("api_regenerate_key"))
        self.assertEqual(response.status_code, 403)


class TestDocsEndpoints(APITestCase):
    def test_docs(self):
        response = self.client.get("/api/docs", follow=True)
        self.assertEqual(response.status_code, 200)


class TestPingEndpointsAndAuthentication(APITestCase):
    fixtures = ["test_users"]

    def test_ping(self):
        response = self.client.get("/api/ping")
        self.assertEqual(response.content.decode("utf-8"), '"pong"')

    def test_auth_ping(self):
        self.assertEqual(self.client.get("/api/auth_ping").status_code, 403)
        self.client.force_authenticate(user=User.objects.get(username="test_user"))
        self.assertEqual(
            self.client.get("/api/auth_ping").content.decode("utf-8"),
            '"pong test_user"',
        )

    # Below tests test authentication methods. For endpoints tests use
    # force_authenticate rather than specific method like token or session.
    def test_auth_ping_with_token(self):
        self.assertEqual(self.client.get("/api/auth_ping").status_code, 403)
        token, _ = Token.objects.get_or_create(user=User.objects.get(username="test_user"))
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
        self.assertEqual(
            self.client.get("/api/auth_ping").content.decode("utf-8"),
            '"pong test_user"',
        )

    def test_auth_ping_with_session(self):
        self.assertEqual(self.client.get("/api/auth_ping").status_code, 403)
        self.assertTrue(self.client.login(username="test_user"))
        self.assertEqual(
            self.client.get("/api/auth_ping").content.decode("utf-8"),
            '"pong test_user"',
        )


class TestPasswordReset(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        self.user = User.objects.create_user("test_email_user", "test@test.com", "test1234")

    def test_reset_password_email_send_existing(self):
        response = self.client.post(reverse("auth_password_reset"), data={"email": self.user.email})
        self.assertEqual(len(mail.outbox), 1)
        self.assertRedirects(response, reverse("auth_password_reset_done"))


class TestAccountDeletion(TestCase):
    fixtures = ["test_users"]

    def setUp(self):
        self.email = "test@test.com"
        self.password = "test123"
        self.user = User.objects.create_user("test_email_user", self.email, self.password)
        self.client.login(username=self.user.username)

    def test_account_deletion_correct_password(self):
        self.client.post(reverse("delete_account"), data={"auth-password": self.password})
        user = User.objects.get(username=self.user.username)
        self.assertFalse(user.is_active)

    def test_account_deletion_incorrect_password(self):
        self.client.post(reverse("delete_account"), data={"auth-password": "now-the-password"})
        user = User.objects.get(username=self.user.username)
        self.assertTrue(user.is_active)

    def test_account_deletion_no_password(self):
        self.client.post(reverse("delete_account"))
        user = User.objects.get(username=self.user.username)
        self.assertTrue(user.is_active)


class TestJsCatalog(TestCase):
    def test_javascript_catalog(self):
        response = self.client.get(reverse("javascript_catalog"))
        self.assertContains(response, "jsi18n_initialized")


class TestPublicMessage(TestCase):
    fixtures = ["test_users", "test_contest"]

    def add_message(self):
        self.model.objects.all().delete()
        self.assertTrue(self.client.login(username="test_admin"))
        contest = Contest.objects.get()
        edit_viewname_kwargs = getattr(self, "edit_viewname_kwargs", {"contest_id": contest.id})
        viewname_kwargs = getattr(self, "viewname_kwargs", {"contest_id": contest.id})

        url = reverse(self.edit_viewname, kwargs=edit_viewname_kwargs)
        post_data = {
            "content": "Test public message",
        }
        response = self.client.post(url, post_data)
        self.assertEqual(response.status_code, 302)

        # Check if message is visible
        self.assertTrue(self.client.login(username="test_user"))
        url = reverse(self.viewname, kwargs=viewname_kwargs)
        response = self.client.get(url)
        self.assertContains(response, "Test public message")

    def contest_controller(self):
        self.model.objects.all().delete()
        contest = Contest.objects.get()
        contest.controller_name = self.controller_name
        contest.save()
        viewname_kwargs = getattr(self, "viewname_kwargs", {"contest_id": contest.id})

        self.assertTrue(self.client.login(username="test_user"))
        url = reverse(self.viewname, kwargs=viewname_kwargs)
        response = self.client.get(url)
        self.assertContains(response, "Test public message")

    def button_visibility(self):
        self.assertTrue(self.client.login(username="test_admin"))
        contest = Contest.objects.get()
        button_viewname_kwargs = getattr(self, "edit_viewname_kwargs", {"contest_id": contest.id})
        url = reverse(self.button_viewname, kwargs=button_viewname_kwargs)
        edit_viewname_kwargs = getattr(self, "edit_viewname_kwargs", {"contest_id": contest.id})
        edit_url = reverse(self.edit_viewname, kwargs=edit_viewname_kwargs)
        response = self.client.get(url)
        self.assertContains(response, edit_url)

        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(url)
        self.assertNotContains(response, edit_url)

    def test_add_message(self):
        if hasattr(self, "model"):
            self.add_message()
        else:
            self.skipTest("model not defined")

    def test_contest_controller(self):
        if hasattr(self, "controller_name"):
            self.contest_controller()
        else:
            self.skipTest("controller_name not defined")

    def test_button_visibility(self):
        if hasattr(self, "button_viewname") and hasattr(self, "edit_viewname"):
            self.button_visibility()
        else:
            self.skipTest("button_viewname or edit_viewname not defined")
