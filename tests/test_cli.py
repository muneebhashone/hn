"""End-to-end CLI tests: argv parsing → main() → stdout/stderr/exit-code.

Most tests mock `http_get_json` for speed and determinism.
A small live-API smoke suite is gated behind the `HN_LIVE=1` env var
(skipped by default) so CI doesn't depend on external services.
"""
import json
import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

import hn


HN_PY = Path(__file__).resolve().parent.parent / "hn.py"


# ----------------------------- helpers ---------------------------------------

def _mock_search_response():
    return {
        "nbHits": 42,
        "nbPages": 3,
        "page": 0,
        "hits": [
            {
                "objectID": "111",
                "title": "<p>Cool story</p>",
                "author": "alice",
                "points": 88,
                "num_comments": 5,
                "created_at_i": 1700000000,
                "url": "https://example.com/story",
                "story_text": None,
            },
            {
                "objectID": "222",
                "title": "Other story",
                "author": "bob",
                "points": 12,
                "num_comments": 0,
                "created_at_i": 1700000100,
                "url": "https://example.com/other",
                "story_text": "intro text",
            },
        ],
    }


def _mock_thread_response():
    return {
        "id": 12345,
        "type": "story",
        "title": "Discussion",
        "text": None,
        "author": "op",
        "points": 50,
        "url": "https://example.com",
        "children": [
            {"id": 2, "type": "comment", "author": "alice", "points": 10,
             "text": "<p>great post</p>", "children": []},
            {"id": 3, "type": "comment", "author": "bob", "points": None,
             "text": "I disagree", "children": []},
        ],
    }


@pytest.fixture
def mock_search(monkeypatch):
    monkeypatch.setattr(hn, "http_get_json", lambda url: _mock_search_response())


@pytest.fixture
def mock_thread(monkeypatch):
    monkeypatch.setattr(hn, "http_get_json", lambda url: _mock_thread_response())


# ----------------------------- search CLI ------------------------------------

class TestSearchCli:
    def test_stdout_is_compact_json(self, capsys, mock_search):
        hn.main(["search", "anything"])
        out = capsys.readouterr().out
        # exactly one line with trailing newline from print()
        assert out.endswith("\n")
        assert out.count("\n") == 1
        # compact JSON has no ", " or ": " separators
        assert ", " not in out
        assert '": "' not in out

    def test_stdout_parses_as_json(self, capsys, mock_search):
        hn.main(["search", "anything"])
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["total"] == 42
        assert parsed["page"] == 0
        assert parsed["nb_pages"] == 3
        assert len(parsed["hits"]) == 2

    def test_default_fields_drop_noise_and_strip_html(self, capsys, mock_search):
        hn.main(["search", "x"])
        parsed = json.loads(capsys.readouterr().out)
        first = parsed["hits"][0]
        assert first["title"] == "Cool story"  # HTML stripped
        assert first["author"] == "alice"
        # noise fields not in DEFAULT_SEARCH_FIELDS shouldn't appear
        assert "_tags" not in first
        assert "_highlightResult" not in first

    def test_fields_all_returns_full_hit(self, capsys, mock_search):
        hn.main(["search", "x", "--fields", "all"])
        parsed = json.loads(capsys.readouterr().out)
        # original mock has no _tags; just check we still got every key
        assert "created_at_i" in parsed["hits"][0]
        assert "url" in parsed["hits"][0]

    def test_pretty_is_human_text(self, capsys, mock_search):
        hn.main(["search", "x", "--pretty"])
        out = capsys.readouterr().out
        assert out.startswith("42 hits")
        assert "• Cool story" in out
        assert "by alice" in out

    def test_unicode_renders_without_encoding_error(self, capsys, monkeypatch):
        canned = {
            "nbHits": 1, "nbPages": 1, "page": 0,
            "hits": [{
                "objectID": "1", "title": "café — naïve résumé",
                "author": "üser", "points": 1, "num_comments": 0,
                "created_at_i": 0, "url": "x", "story_text": None,
            }],
        }
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        hn.main(["search", "--pretty"])
        out = capsys.readouterr().out
        assert "café" in out
        assert "üser" in out

    def test_unicode_in_json_not_escaped(self, capsys, monkeypatch):
        canned = {
            "nbHits": 1, "nbPages": 1, "page": 0,
            "hits": [{"objectID": "1", "title": "café", "author": "a",
                      "points": 1, "num_comments": 0, "created_at_i": 0,
                      "url": "x", "story_text": None}],
        }
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        hn.main(["search"])
        out = capsys.readouterr().out
        # ensure_ascii=False keeps raw chars instead of é
        assert "café" in out
        assert "caf\\u00e9" not in out

    def test_missing_query_works(self, capsys, mock_search):
        # No positional query should be fine (uses date sort)
        hn.main(["search", "--tag", "front_page", "--limit", "5"])
        parsed = json.loads(capsys.readouterr().out)
        assert "hits" in parsed


# ----------------------------- thread CLI ------------------------------------

class TestThreadCli:
    def test_stdout_is_compact_json(self, capsys, mock_thread):
        hn.main(["thread", "12345"])
        out = capsys.readouterr().out
        assert out.count("\n") == 1
        parsed = json.loads(out)
        assert parsed["id"] == 12345
        assert len(parsed["children"]) == 2

    def test_url_form_accepted(self, capsys, mock_thread):
        hn.main(["thread", "https://news.ycombinator.com/item?id=12345"])
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["id"] == 12345

    def test_html_stripped_in_comments(self, capsys, mock_thread):
        hn.main(["thread", "12345"])
        parsed = json.loads(capsys.readouterr().out)
        # node 2's text was "<p>great post</p>"
        node2 = next(c for c in parsed["children"] if c["id"] == 2)
        assert node2["text"] == "great post"

    def test_no_strip_keeps_html(self, capsys, mock_thread):
        hn.main(["thread", "12345", "--no-strip-html"])
        parsed = json.loads(capsys.readouterr().out)
        node2 = next(c for c in parsed["children"] if c["id"] == 2)
        assert node2["text"] == "<p>great post</p>"

    def test_depth_zero(self, capsys, mock_thread):
        hn.main(["thread", "12345", "--depth", "0"])
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["children"] == []

    def test_pretty_renders_tree(self, capsys, mock_thread):
        hn.main(["thread", "12345", "--pretty"])
        out = capsys.readouterr().out
        assert "# Discussion" in out
        assert "• alice" in out
        assert "great post" in out

    def test_invalid_id_format_exits_5(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.main(["thread", "not-a-thing"])
        assert exc.value.code == 5
        err = json.loads(capsys.readouterr().err)
        assert err["status"] == 5
        assert "could not extract" in err["error"]


# ----------------------------- error paths ----------------------------------

class TestErrorPaths:
    def test_invalid_since_exits_structured_json(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.main(["search", "x", "--since", "garbage"])
        assert exc.value.code == 7
        err = json.loads(capsys.readouterr().err)
        assert err["status"] == 7
        assert "invalid duration" in err["error"]

    def test_negative_numeric_option_exits_structured_json(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.main(["thread", "12345", "--top", "-1"])
        assert exc.value.code == 7
        err = json.loads(capsys.readouterr().err)
        assert err == {"error": "--top must be >= 0", "status": 7}

    def test_http_500_exits_2(self, capsys, monkeypatch):
        def boom(req, timeout):
            raise urllib.error.HTTPError(
                "http://x", 500, "Internal Server Error", {}, None
            )
        monkeypatch.setattr(hn.urllib.request, "urlopen", boom)
        with pytest.raises(SystemExit) as exc:
            hn.main(["search", "x"])
        assert exc.value.code == 2
        err = json.loads(capsys.readouterr().err)
        assert "HTTP 500" in err["error"]
        assert err["status"] == 2

    def test_network_error_exits_3(self, capsys, monkeypatch):
        def boom(req, timeout):
            raise urllib.error.URLError("no route")
        monkeypatch.setattr(hn.urllib.request, "urlopen", boom)
        with pytest.raises(SystemExit) as exc:
            hn.main(["search", "x"])
        assert exc.value.code == 3
        err = json.loads(capsys.readouterr().err)
        assert err["status"] == 3

    def test_malformed_json_exits_4(self, capsys, monkeypatch):
        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return b"<html>not json</html>"
        monkeypatch.setattr(
            hn.urllib.request, "urlopen", lambda req, timeout: FakeResp()
        )
        with pytest.raises(SystemExit) as exc:
            hn.main(["search", "x"])
        assert exc.value.code == 4

    def test_missing_subcommand_exits_nonzero(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.main([])
        assert exc.value.code != 0
        err = json.loads(capsys.readouterr().err)
        assert err["status"] == 7

    def test_unknown_subcommand_exits_nonzero(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.main(["bogus"])
        assert exc.value.code != 0
        err = json.loads(capsys.readouterr().err)
        assert err["status"] == 7
        assert "invalid choice" in err["error"]


# --------------------------- live API smoke ---------------------------------

LIVE_REASON = "set HN_LIVE=1 to run live API smoke tests (real network)"


@pytest.mark.skipif(not os.environ.get("HN_LIVE"), reason=LIVE_REASON)
class TestLiveApi:
    """Real-network checks. Hits the actual Algolia API.

    Run with: HN_LIVE=1 uv run --group dev pytest -k Live
    """

    def test_search_front_page(self):
        result = subprocess.run(
            [sys.executable, str(HN_PY), "search", "--tag", "front_page", "--limit", "3"],
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert isinstance(data.get("total"), int)
        assert len(data["hits"]) <= 3
        for hit in data["hits"]:
            assert "objectID" in hit
            assert "title" in hit

    def test_thread_classic(self):
        # item 8863 is "Dropbox - Throw away your USB drives" - one of HN's oldest viral threads
        result = subprocess.run(
            [sys.executable, str(HN_PY), "thread", "8863", "--depth", "1"],
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert data["id"] == 8863
        assert "children" in data

    def test_invalid_thread_exits_nonzero(self):
        result = subprocess.run(
            [sys.executable, str(HN_PY), "thread", "999999999999"],
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert result.returncode != 0
        # stderr should be parseable JSON
        err = json.loads(result.stderr)
        assert "error" in err
