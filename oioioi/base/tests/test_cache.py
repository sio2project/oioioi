import socket
import time

from oioioi.base.cache import FaultTolerantPyMemcacheCache
from oioioi.base.tests import TestCase


class TestFaultTolerantPyMemcacheCache(TestCase):
    def test_unreachable_server_is_a_miss(self):
        # Nothing listens on port 1, so every operation fails to connect.
        cache = FaultTolerantPyMemcacheCache("127.0.0.1:1", {})
        with self.assertLogs("oioioi.base.cache", "WARNING"):
            self.assertIsNone(cache.get("key"))
        self.assertEqual(cache.get("key", "default"), "default")
        self.assertEqual(cache.get_many(["a", "b"]), {})
        self.assertFalse(cache.add("key", 1))
        cache.set("key", 1)
        self.assertEqual(cache.set_many({"a": 1}), ["a"])

    def test_unreachable_server_incr_decr_and_deletes_fail(self):
        cache = FaultTolerantPyMemcacheCache("127.0.0.1:1", {})

        with self.assertRaises((cache._lib.exceptions.MemcacheError, OSError)):
            cache.incr("key")
        with self.assertRaises((cache._lib.exceptions.MemcacheError, OSError)):
            cache.decr("key")
        with self.assertRaises((cache._lib.exceptions.MemcacheError, OSError)):
            cache.delete("key")
        with self.assertRaises((cache._lib.exceptions.MemcacheError, OSError)):
            cache.delete_many(["a"])

    def test_unresponsive_server_times_out_quickly(self):
        with socket.create_server(("127.0.0.1", 0)) as sock:
            port = sock.getsockname()[1]
            cache = FaultTolerantPyMemcacheCache(f"127.0.0.1:{port}", {})

            start = time.perf_counter()
            with self.assertLogs("oioioi.base.cache", "WARNING"):
                self.assertIsNone(cache.get("key"))
            self.assertLess(time.perf_counter() - start, 1)
