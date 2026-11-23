import atexit
import functools
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.parse
from contextlib import contextmanager
from unittest import SkipTest, mock, skip

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders as staticfiles_finders
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.servers.basehttp import WSGIServer
from django.db import DEFAULT_DB_ALIAS, connections
from django.test import TestCase as DjangoTestCase
from django.test import override_settings
from django.test.testcases import LiveServerThread, QuietWSGIRequestHandler
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import empty
from django.utils.translation import gettext_lazy as _

try:
    from unittest.mock import patch
except ImportError:
    from unittest.mock import patch


class parametrize:
    """Turn a ``TestCase`` method into one test method per case.

    ``pytest.mark.parametrize`` does not work on ``unittest.TestCase`` methods,
    so use this instead. The arguments are the same as in pytest::

        class TestUtils(TestCase):
            @parametrize(("filename", "expected"), [("a.tar.gz", ("a", ".tar.gz")), ("b.zip", ("b", ".zip"))])
            def test_split(self, filename, expected):
                self.assertEqual(split_extension(filename), expected)

    creates ``test_split_0_a_tar_gz`` and ``test_split_1_b_zip`` and removes
    ``test_split``, so each case passes or fails on its own and can be selected
    with ``-k``. It has to be the outermost decorator of the method.
    A generated name that already exists on the class is an error.
    Readable name suffixes are only added for plain strings, bytes, numbers
    and booleans; other values use the case index to keep collection stable
    across parallel workers.

    A class-level ``@patch`` cannot be combined with a method-level ``@patch``
    below ``@parametrize``, because the generated methods share its ``patchings`` list.

    The names and values follow the same rules as in pytest:

    - the names are a tuple or list, or a comma-separated string (``"a, b"``;
      empty names are ignored, so ``"a,b,"`` is ``("a", "b")``);
    - with a single name in a string without a trailing comma (``"a"``), each
      value is the argument itself; otherwise (``"a,"``, ``("a",)``, ``"a, b"``)
      each value is a sequence with one item per name;
    - an empty list of values gives one skipped test instead of no test.

    Only plain values are supported: ``pytest.param(...)`` (ids, marks) and
    the ``ids`` and ``indirect`` arguments of ``pytest.mark.parametrize`` are not.
    """

    def __init__(self, argnames, argvalues):
        if isinstance(argnames, str):
            has_trailing_comma = argnames.rstrip().endswith(",")
            argnames = [name.strip() for name in argnames.split(",") if name.strip()]
            self.plain_values = len(argnames) == 1 and not has_trailing_comma
        else:
            self.plain_values = False
        self.argnames = tuple(argnames)
        self.argvalues = list(argvalues)
        self.func = None

    def __call__(self, func):
        self.func = func
        return self

    def __set_name__(self, owner, name):
        test_name = f"{owner.__qualname__}.{name}"
        if not self.argvalues:
            reason = f"got empty parameter set for ({', '.join(self.argnames)})"
            setattr(owner, name, skip(reason)(self._make_case(owner, name, {})))
            return
        cases = []
        for index, values in enumerate(self.argvalues):
            if self.plain_values:
                values = (values,)
            try:
                count = len(values)
            except TypeError:
                raise TypeError(
                    f"{test_name}: case {index}: expected a sequence of values, "
                    f"for a single value use a one-element tuple like ('value',), got {type(values).__name__}: {values!r}"
                ) from None
            if count != len(self.argnames):
                raise ValueError(f"{test_name}: case {index} has {count} values {values!r} for {len(self.argnames)} names {self.argnames!r}")
            kwargs = dict(zip(self.argnames, values, strict=True))
            # Only built-in scalar types have a stable representation across workers.
            first = values[0] if count else None
            simple = type(first) in (str, bytes, int, float, bool)
            case_id = re.sub(r"\W+", "_", str(first)).strip("_")[:40] if simple else ""
            case_name = f"{name}_{index}_{case_id}" if case_id else f"{name}_{index}"
            if case_name in vars(owner):
                raise ValueError(f"{test_name}: generated test name {case_name!r} already exists on {owner.__qualname__}")
            cases.append((case_name, kwargs))
        for case_name, kwargs in cases:
            setattr(owner, case_name, self._make_case(owner, case_name, kwargs))
        delattr(owner, name)

    def _make_case(self, owner, case_name, kwargs):
        func = self.func

        def case(self):
            return func(self, **kwargs)

        # Copies __module__, __doc__, __dict__ (pytest marks such as @pytest.mark.slow,
        # @unittest.expectedFailure) and sets __wrapped__ (pytest reports the original location).
        functools.update_wrapper(case, func)
        case.__name__ = case_name
        case.__qualname__ = f"{owner.__qualname__}.{case_name}"
        return case


# Based on: https://github.com/revsys/django-test-plus/blob/master/test_plus/test.py#L30
class _AssertNumQueriesLessThanContext(CaptureQueriesContext):
    def __init__(self, test_case, num, connection):
        self.test_case = test_case
        self.num = num
        super().__init__(connection)

    def __exit__(self, exc_type, exc_value, traceback):
        super().__exit__(exc_type, exc_value, traceback)
        if exc_type is not None:
            return
        executed = len(self)
        self.test_case.assertTrue(
            executed < self.num,
            f"{executed} queries executed, expected less than {self.num}",
        )


class TestCase(DjangoTestCase):
    def setUp(self):
        csrf_patch = mock.patch("django.middleware.csrf.get_token", mock.Mock(return_value="deterministicToken"))

        csrf_patch.start()
        self.addCleanup(csrf_patch.stop)

    # Based on: https://github.com/revsys/django-test-plus/blob/master/test_plus/test.py#L236
    def assertNumQueriesLessThan(self, num, *args, **kwargs):
        func = kwargs.pop("func", None)
        using = kwargs.pop("using", DEFAULT_DB_ALIAS)
        conn = connections[using]

        context = _AssertNumQueriesLessThanContext(self, num, conn)
        if func is None:
            return context

        with context:
            func(*args, **kwargs)

    def assertRegex(self, text, regex, msg=None):
        super(DjangoTestCase, self).assertRegex(text, regex, msg)

    def assertNotRegex(self, text, regex, msg=None):
        super(DjangoTestCase, self).assertNotRegex(text, regex, msg)


class IgnorePasswordAuthBackend:
    """An authentication backend which accepts any password for an existing
    user.

    It's configured in ``test_settings.py`` and available for all tests.
    """

    supports_authentication = True
    description = _("Testing backend")

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username:
            return None
        if password:
            return None
        try:
            return User.objects.get(username=username)
        except User.DoesNotExist:
            raise AssertionError(
                f"Tried to log in as {username!r} without password, but such a user does not exist. Probably the test forgot to import a database fixture."
            )

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


class FakeTimeMiddleware:
    _fake_timestamp = threading.local()

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        self._process_request(request)

        return self.get_response(request)

    def _process_request(self, request):
        if not hasattr(request, "timestamp"):
            raise ImproperlyConfigured("FakeTimeMiddleware must go after TimestampingMiddleware")
        fake_timestamp = getattr(self._fake_timestamp, "value", None)
        if fake_timestamp:
            request.timestamp = fake_timestamp


@contextmanager
def fake_time(timestamp):
    """A context manager which causes all requests having the specified
    timestamp, regardless of the real wall clock time."""
    cache.clear()
    FakeTimeMiddleware._fake_timestamp.value = timestamp
    try:
        yield
    finally:
        del FakeTimeMiddleware._fake_timestamp.value


@contextmanager
def fake_timezone_now(timestamp):
    with patch.object(timezone, "now", return_value=timestamp):
        with fake_time(timestamp):
            yield


def get_url(url_or_viewname, qs, *args, **kwargs):
    if url_or_viewname.startswith("/"):
        url = url_or_viewname
        assert not args
        assert not kwargs
    else:
        url = reverse(url_or_viewname, *args, **kwargs)
    if qs:
        url += "?" + urllib.parse.urlencode(qs)
    return url


def check_not_accessible(testcase, url_or_viewname, qs=None, *args, **kwargs):
    data = kwargs.pop("data", {})
    url = get_url(url_or_viewname, qs, *args, **kwargs)
    response = testcase.client.get(url, data=data, follow=True)
    testcase.assertIn(response.status_code, (403, 404, 200))
    if response.status_code == 200:
        testcase.assertIn("/login/", repr(response.redirect_chain))


def check_is_accessible(testcase, url_or_viewname, qs=None, *args, **kwargs):
    data = kwargs.pop("data", {})
    url = get_url(url_or_viewname, qs, *args, **kwargs)
    response = testcase.client.get(url, data=data, follow=True)
    testcase.assertNotIn(response.status_code, (403, 404))
    if response.status_code == 200:
        testcase.assertNotIn("/login/", repr(response.redirect_chain))


def check_ajax_not_accessible(testcase, url_or_viewname, *args, **kwargs):
    data = kwargs.pop("data", {})
    url = get_url(url_or_viewname, None, *args, **kwargs)
    response = testcase.client.get(url, data=data, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    testcase.assertIn(response.status_code, (403, 404))


class TestsUtilsMixin:
    def assertAllIn(self, elems, container, msg=None):
        """Checks that ``container`` contains all ``elems``."""
        for e in elems:
            self.assertIn(e, container, msg)

    def assertNoneIn(self, elems, container, msg=None):
        """Checks that ``container`` doesn't contain any of ``elems``."""
        for e in elems:
            self.assertNotIn(e, container, msg)


def needs_linux(fn):
    fn = pytest.mark.needs_linux(fn)
    return pytest.mark.skipif(sys.platform not in ("linux", "linux2"), reason="This test needs Linux")(fn)


def needs_latex(fn):
    fn = pytest.mark.needs_latex(fn)
    return pytest.mark.skipif(shutil.which("pdflatex") is None, reason="This test needs Latex")(fn)


class _SerializedWSGIServer(WSGIServer):
    """A single-threaded WSGI server that holds ``lock`` while it handles a request."""

    def __init__(self, *args, lock, **kwargs):
        super().__init__(*args, **kwargs)
        self.lock = lock

    def process_request(self, request, client_address):
        with self.lock:
            super().process_request(request, client_address)


class _SerializedLiveServerThread(LiveServerThread):
    # With in-memory SQLite, the live server and the test thread share one database connection. Django's default
    # ThreadedWSGIServer lets a page's parallel requests (e.g. /status and the message polling) use it at the same
    # time, so their ATOMIC_REQUESTS transactions interleave and fail with "no such savepoint".
    lock = threading.Lock()

    def _create_server(self, connections_override=None):
        return _SerializedWSGIServer((self.host, self.port), QuietWSGIRequestHandler, allow_reuse_address=False, lock=self.lock)


class BrowserTestCase(StaticLiveServerTestCase):
    """Base class for tests that open pages of a live server in a headless browser (Playwright).

    Chromium is the default; override ``browser_name`` to test another Playwright browser.

    The tests are marked with ``browser`` (deselect them with ``-m "not browser"``). They are skipped when
    Playwright, the webpack bundles (``dist_webpack/``) or the browser is missing, unless
    ``OIOIOI_BROWSER_TESTS_REQUIRED`` is set (as in CI), in which case they fail.

    The live server handles one request at a time. Code in the test thread that may run while a page is still
    sending requests (e.g. polling) should hold ``server_lock``, as :meth:`new_browser_context` and the database
    flush after each test do.
    """

    pytestmark = pytest.mark.browser
    browser_name = "chromium"
    server_thread_class = _SerializedLiveServerThread
    server_lock = _SerializedLiveServerThread.lock

    @classmethod
    def _skip(cls, reason):
        if os.environ.get("OIOIOI_BROWSER_TESTS_REQUIRED", "").lower() not in ("", "0", "false", "no"):
            raise AssertionError(f"{reason} (OIOIOI_BROWSER_TESTS_REQUIRED is set)")
        raise SkipTest(reason)

    @classmethod
    def setUpClass(cls):
        if importlib.util.find_spec("playwright") is None:
            cls._skip("Playwright is not installed (run `uv sync --group browser`)")
        for bundle in ("jquery.bundle.js", "index.bundle.js"):
            if staticfiles_finders.find(bundle) is None:
                cls._skip(f"{bundle} is missing (run `pnpm install --frozen-lockfile && pnpm run build`)")

        from playwright.sync_api import Error, sync_playwright

        cls._playwright = sync_playwright().start()
        try:
            cls.browser = getattr(cls._playwright, cls.browser_name).launch()
        except Error as e:
            cls._playwright.stop()
            cls._skip(f"Cannot launch {cls.browser_name} (run `uv run playwright install --with-deps {cls.browser_name}`): {e}")

        # Playwright's sync API runs an event loop in this thread, so Django would refuse ORM calls
        # (SynchronousOnlyOperation) without this.
        cls._old_async_unsafe = os.environ.get("DJANGO_ALLOW_ASYNC_UNSAFE")
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        try:
            super().setUpClass()
        except Exception:
            cls._close_browser()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            cls._close_browser()

    def _fixture_teardown(self):
        # A request sent by a page just before its context was closed may still be running.
        with self.server_lock:
            super()._fixture_teardown()

    @classmethod
    def _close_browser(cls):
        try:
            try:
                cls.browser.close()
            finally:
                cls._playwright.stop()
        finally:
            if cls._old_async_unsafe is None:
                os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)
            else:
                os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = cls._old_async_unsafe

    def new_browser_context(self, username=None, **kwargs):
        """Returns a new browser context, logged in as ``username`` if given.

        ``kwargs`` are passed to Playwright's ``Browser.new_context`` (e.g. ``viewport``).
        """
        context = self.browser.new_context(**kwargs)
        if username is not None:
            with self.server_lock:
                self.client.force_login(User.objects.get(username=username))
            session_cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]
            context.add_cookies([{"name": session_cookie.key, "value": session_cookie.value, "url": self.live_server_url}])
        return context


class StyledBrowserTestCase(BrowserTestCase):
    """A :class:`BrowserTestCase` that serves the real stylesheets, as in production.

    The test settings disable django-compressor, so pages link the raw ``.scss`` files and the browser ignores them.
    This class turns the compressor and the SCSS precompiler back on, so pages look as they do in production.
    Use it for screenshots and for tests that depend on CSS (visibility, layout at a given viewport width).

    :meth:`screenshot` saves full-page screenshots to the ``OIOIOI_SCREENSHOT_DIR`` directory, if it is set.
    """

    _compress_root = None

    @classmethod
    def setUpClass(cls):
        from oioioi import default_settings

        cls._styled_settings = override_settings(
            COMPRESS_ENABLED=True,
            COMPRESS_PRECOMPILERS=default_settings.COMPRESS_PRECOMPILERS,
            COMPRESS_ROOT=cls._get_compress_root(),
            # Changing STATIC_ROOT (to the same value) makes Django drop the cached storages and staticfiles finders,
            # which keep the COMPRESS_ROOT they were created with.
            STATIC_ROOT=settings.STATIC_ROOT,
        )
        cls._styled_settings.enable()
        cls._reset_compressor_storage()
        try:
            super().setUpClass()
        except BaseException:
            cls._disable_styled_settings()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            cls._disable_styled_settings()

    @classmethod
    def _disable_styled_settings(cls):
        cls._styled_settings.disable()
        cls._reset_compressor_storage()

    @staticmethod
    def _get_compress_root():
        """Returns a temporary directory for the compiled stylesheets, shared by all classes and removed at exit."""
        if StyledBrowserTestCase._compress_root is None:
            StyledBrowserTestCase._compress_root = tempfile.mkdtemp(prefix="oioioi-compress-")
            atexit.register(shutil.rmtree, StyledBrowserTestCase._compress_root, ignore_errors=True)
        return StyledBrowserTestCase._compress_root

    @staticmethod
    def _reset_compressor_storage():
        from compressor.storage import default_storage

        default_storage._wrapped = empty

    def screenshot(self, page, name):
        """Saves a full-page screenshot as ``<OIOIOI_SCREENSHOT_DIR>/<name>.png``; does nothing if the variable is unset."""
        directory = os.environ.get("OIOIOI_SCREENSHOT_DIR")
        if directory:
            page.screenshot(path=os.path.join(directory, f"{name}.png"), full_page=True)
