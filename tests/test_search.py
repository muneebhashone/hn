"""Tests for the `search` subcommand: URL building, field trimming, cmd_search."""
import argparse
import urllib.parse

import pytest

import hn


def make_search_args(**overrides) -> argparse.Namespace:
    """Build a Namespace matching what argparse for `search` produces.

    Defaults mirror those declared in `build_parser()`.
    """
    defaults = dict(
        cmd="search",
        query=None,
        tag=[],
        sort=None,
        since=None,
        until=None,
        min_points=None,
        min_comments=None,
        limit=20,
        page=0,
        fields=hn.DEFAULT_SEARCH_FIELDS,
        no_strip_html=False,
        pretty=False,
    )
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def split_url(url: str):
    parts = urllib.parse.urlparse(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path}"
    qs = urllib.parse.parse_qs(parts.query)
    return base, qs


class TestSortSelection:
    def test_query_alone_picks_relevance(self):
        base, _ = split_url(hn.build_search_url(make_search_args(query="rust")))
        assert base == hn.SEARCH_URL

    def test_no_query_picks_date(self):
        base, _ = split_url(hn.build_search_url(make_search_args()))
        assert base == hn.SEARCH_BY_DATE_URL

    def test_explicit_sort_date_overrides_query(self):
        base, _ = split_url(
            hn.build_search_url(make_search_args(query="rust", sort="date"))
        )
        assert base == hn.SEARCH_BY_DATE_URL

    def test_explicit_sort_relevance_overrides_no_query(self):
        base, _ = split_url(
            hn.build_search_url(make_search_args(sort="relevance"))
        )
        assert base == hn.SEARCH_URL


class TestQueryAndTags:
    def test_query_param_passed_through(self):
        _, qs = split_url(hn.build_search_url(make_search_args(query="claude code")))
        assert qs["query"] == ["claude code"]

    def test_query_special_chars_urlencoded(self):
        url = hn.build_search_url(make_search_args(query="c++ & go"))
        # urlencoded round-trip should give us the same string back
        _, qs = split_url(url)
        assert qs["query"] == ["c++ & go"]

    def test_single_tag(self):
        _, qs = split_url(hn.build_search_url(make_search_args(tag=["front_page"])))
        assert qs["tags"] == ["front_page"]

    def test_multiple_tags_joined_with_comma(self):
        _, qs = split_url(
            hn.build_search_url(make_search_args(tag=["story", "front_page"]))
        )
        assert qs["tags"] == ["story,front_page"]

    def test_no_tag_omits_tags_param(self):
        _, qs = split_url(hn.build_search_url(make_search_args()))
        assert "tags" not in qs


class TestNumericFilters:
    def test_min_points_alone(self):
        _, qs = split_url(hn.build_search_url(make_search_args(min_points=50)))
        assert qs["numericFilters"] == ["points>=50"]

    def test_min_comments_alone(self):
        _, qs = split_url(hn.build_search_url(make_search_args(min_comments=20)))
        assert qs["numericFilters"] == ["num_comments>=20"]

    def test_both_combined(self):
        _, qs = split_url(
            hn.build_search_url(make_search_args(min_points=10, min_comments=5))
        )
        assert qs["numericFilters"] == ["points>=10,num_comments>=5"]

    def test_since_until_both_present(self, monkeypatch):
        monkeypatch.setattr(hn.time, "time", lambda: 1_700_000_000)
        _, qs = split_url(
            hn.build_search_url(make_search_args(since="7d", until="1d"))
        )
        nf = qs["numericFilters"][0]
        assert "created_at_i>" in nf
        assert "created_at_i<" in nf
        # since (older) should be smaller epoch than until (more recent)
        parts = nf.split(",")
        since_v = int([p for p in parts if ">" in p][0].split(">")[1])
        until_v = int([p for p in parts if "<" in p][0].split("<")[1])
        assert since_v < until_v

    def test_since_absolute_date(self):
        _, qs = split_url(hn.build_search_url(make_search_args(since="2024-01-01")))
        expected_epoch = 1704067200  # 2024-01-01 UTC
        assert qs["numericFilters"] == [f"created_at_i>{expected_epoch}"]

    def test_no_filters_omits_param(self):
        _, qs = split_url(hn.build_search_url(make_search_args()))
        assert "numericFilters" not in qs


class TestLimitAndPage:
    def test_default_limit(self):
        _, qs = split_url(hn.build_search_url(make_search_args()))
        assert qs["hitsPerPage"] == ["20"]

    def test_limit_clamped_above_100(self):
        _, qs = split_url(hn.build_search_url(make_search_args(limit=999)))
        assert qs["hitsPerPage"] == ["100"]

    def test_limit_clamped_below_1(self):
        _, qs = split_url(hn.build_search_url(make_search_args(limit=0)))
        assert qs["hitsPerPage"] == ["1"]

    def test_limit_negative_clamped(self):
        _, qs = split_url(hn.build_search_url(make_search_args(limit=-5)))
        assert qs["hitsPerPage"] == ["1"]

    def test_page_param_emitted(self):
        _, qs = split_url(hn.build_search_url(make_search_args(page=3)))
        assert qs["page"] == ["3"]

    def test_page_zero_omitted(self):
        _, qs = split_url(hn.build_search_url(make_search_args(page=0)))
        assert "page" not in qs


class TestTrimHit:
    def test_keeps_only_listed_fields(self):
        hit = {"a": 1, "b": 2, "c": 3}
        assert hn.trim_hit(hit, ["a", "c"], False) == {"a": 1, "c": 3}

    def test_skips_missing_fields(self):
        hit = {"a": 1}
        assert hn.trim_hit(hit, ["a", "b", "z"], False) == {"a": 1}

    def test_strips_html_in_text_fields(self):
        hit = {
            "title": "<p>T</p>",
            "story_text": "a &amp; b",
            "comment_text": "<i>x</i>",
            "author": "<should-not-touch>",
        }
        out = hn.trim_hit(
            hit, ["title", "story_text", "comment_text", "author"], strip_html=True
        )
        assert out["title"] == "T"
        assert out["story_text"] == "a & b"
        assert out["comment_text"] == "x"
        # 'author' is not in the text-fields whitelist, so it stays raw
        assert out["author"] == "<should-not-touch>"

    def test_no_strip_keeps_html(self):
        hit = {"title": "<p>T</p>"}
        assert hn.trim_hit(hit, ["title"], strip_html=False) == {"title": "<p>T</p>"}


class TestCmdSearch:
    @pytest.fixture
    def canned(self):
        return {
            "nbHits": 100,
            "nbPages": 5,
            "page": 0,
            "hits": [
                {
                    "objectID": "1",
                    "title": "<p>foo</p>",
                    "author": "alice",
                    "points": 10,
                    "num_comments": 3,
                    "created_at_i": 1700000000,
                    "url": "https://example.com",
                    "story_text": "raw &amp; html",
                    "_tags": ["story"],
                    "_highlightResult": {"title": {"value": "..."}},
                }
            ],
        }

    def test_returns_envelope_with_total_and_paging(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(make_search_args(query="x"))
        assert result["total"] == 100
        assert result["page"] == 0
        assert result["nb_pages"] == 5
        assert "query_url" in result
        assert len(result["hits"]) == 1

    def test_default_fields_drop_noise(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(make_search_args(query="x"))
        hit = result["hits"][0]
        # noisy fields gone
        assert "_tags" not in hit
        assert "_highlightResult" not in hit
        # useful fields kept
        assert hit["title"] == "foo"  # HTML stripped
        assert hit["story_text"] == "raw & html"
        assert hit["author"] == "alice"

    def test_default_fields_keep_comment_context(self, monkeypatch):
        canned = {
            "nbHits": 1,
            "nbPages": 1,
            "page": 0,
            "hits": [
                {
                    "objectID": "2",
                    "story_id": 1,
                    "parent_id": 1,
                    "story_title": "Launch thread",
                    "comment_text": "Try &lt;code&gt;",
                    "author": "alice",
                    "_tags": ["comment"],
                }
            ],
        }
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(make_search_args(query="x", tag=["comment"]))
        hit = result["hits"][0]
        assert hit["story_title"] == "Launch thread"
        assert hit["comment_text"] == "Try <code>"
        assert hit["story_id"] == 1
        assert hit["parent_id"] == 1

    def test_custom_fields_respected(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(
            make_search_args(query="x", fields="objectID,title")
        )
        assert set(result["hits"][0].keys()) == {"objectID", "title"}

    def test_fields_none_returns_full_hit(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(make_search_args(query="x", fields=None))
        # _tags survives but text fields still HTML-stripped
        assert "_tags" in result["hits"][0]
        assert result["hits"][0]["title"] == "foo"
        assert result["hits"][0]["story_text"] == "raw & html"

    def test_no_strip_html_keeps_raw(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(
            make_search_args(query="x", fields=None, no_strip_html=True)
        )
        assert result["hits"][0]["title"] == "<p>foo</p>"
        assert result["hits"][0]["story_text"] == "raw &amp; html"

    def test_whitespace_in_fields_csv_stripped(self, monkeypatch, canned):
        monkeypatch.setattr(hn, "http_get_json", lambda url: canned)
        result = hn.cmd_search(
            make_search_args(query="x", fields="objectID , title , author")
        )
        assert set(result["hits"][0].keys()) == {"objectID", "title", "author"}

    def test_missing_nbHits_falls_back_to_hit_count(self, monkeypatch):
        monkeypatch.setattr(
            hn, "http_get_json", lambda url: {"hits": [{"objectID": "1"}]}
        )
        result = hn.cmd_search(make_search_args(query="x"))
        assert result["total"] == 1
