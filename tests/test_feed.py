import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

src = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(src / "lib"))
loader = importlib.machinery.SourceFileLoader("news_hook", str(src / "gamemode-news-hook"))
hook = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(hook)


class Response(io.BytesIO):
    def __init__(self, value, etag):
        super().__init__(json.dumps(value).encode())
        self.headers = {"ETag": etag}


class FeedTest(unittest.TestCase):
    def setUp(self):
        hook._repo_cache.clear()
        self.cfg = {"repo_mirrors": ["https://a.invalid/feed", "https://b.invalid/feed"]}

    def request_feed(self, *results):
        def respond(req, timeout):
            url, validator, outcome = next(pending)
            self.assertEqual(req.full_url, url)
            self.assertEqual(req.get_header("If-none-match"), validator)
            if isinstance(outcome, int):
                raise HTTPError(url, outcome, "", {}, None)
            return Response(*outcome)
        pending = iter(results)
        with patch.object(hook.urllib.request, "urlopen", side_effect=respond) as request:
            raw = hook.fetch_repo_announcements(self.cfg)
        self.assertEqual(request.call_count, len(results))
        return raw

    def test_304_body_is_scoped_to_mirror(self):
        a, b = self.cfg["repo_mirrors"]
        body_a, body_b = [{"title": "A"}], [{"title": "B"}]
        self.assertEqual(self.request_feed((a, None, (body_a, '"a"'))), body_a)
        self.assertEqual(self.request_feed((a, '"a"', 503), (b, None, (body_b, '"b"'))), body_b)
        self.assertEqual(self.request_feed((a, '"a"', 304)), body_a)

    def test_empty_is_success_not_transport_failure(self):
        a, b = self.cfg["repo_mirrors"]
        self.assertEqual(self.request_feed((a, None, ([], '"empty"'))), [])
        self.assertEqual(self.request_feed((a, '"empty"', 304)), [])
        self.assertIsNone(self.request_feed((a, '"empty"', 503), (b, None, 503)))

    def test_invalid_response_does_not_update_validator(self):
        a, b = self.cfg["repo_mirrors"]
        good = [{"title": "good"}]
        self.assertEqual(self.request_feed((a, None, (good, '"good"'))), good)
        self.assertIsNone(self.request_feed((a, '"good"', ([None], '"bad"')), (b, None, 304)))
        self.assertEqual(self.request_feed((a, '"good"', 304)), good)

    def test_no_etag_clears_old_validator(self):
        a, _ = self.cfg["repo_mirrors"]
        self.assertEqual(self.request_feed((a, None, ([], '"old"'))), [])
        self.assertEqual(self.request_feed((a, '"old"', ([], None))), [])
        self.assertEqual(self.request_feed((a, None, ([], None))), [])


class MonitorTest(unittest.TestCase):
    def test_periodic_valid_empty_then_recovery_without_reinject(self):
        cfg = {"cef_host": "localhost", "cef_port": 8080, "monitor_interval": 5,
               "repo_refresh_interval": 1, "prefetched_events": [{"title": "old"}]}
        new = [{"title": "new"}]
        connect = Mock()
        evaluate = Mock(side_effect=["alive", "[]"] * 3)
        with patch.object(hook, "_shutdown", False), \
                patch.object(hook.cef, "connect", connect), \
                patch.object(hook.cef, "evaluate", evaluate), \
                patch.object(hook, "fetch_repo_announcements", side_effect=[None, [], new]), \
                patch.object(hook, "push_repo_to_both") as push, \
                patch.object(hook.time, "time", side_effect=[0, 1, 1, 2, 2, 3, 3]), \
                patch.object(hook.time, "sleep", side_effect=[None, None, None, StopIteration]):
            with self.assertRaises(StopIteration):
                hook.monitor_cef(cfg, "/sjc", "/bp")
        self.assertEqual(evaluate.call_count, 6)
        self.assertEqual([args[3] for args, _ in push.call_args_list], [[], new])
        self.assertEqual(cfg["prefetched_events"], new)


if __name__ == "__main__":
    unittest.main()
