"""Pure-function tests: parse_duration, clean_html, resolve_item_id."""
from datetime import datetime, timezone

import pytest

import hn

FROZEN_NOW = 1_700_000_000


@pytest.fixture
def frozen_time(monkeypatch):
    monkeypatch.setattr(hn.time, "time", lambda: FROZEN_NOW)


class TestParseDurationRelative:
    def test_seconds(self, frozen_time):
        assert hn.parse_duration("30s") == FROZEN_NOW - 30

    def test_hours(self, frozen_time):
        assert hn.parse_duration("24h") == FROZEN_NOW - 86400

    def test_days(self, frozen_time):
        assert hn.parse_duration("7d") == FROZEN_NOW - 7 * 86400

    def test_weeks(self, frozen_time):
        assert hn.parse_duration("2w") == FROZEN_NOW - 2 * 7 * 86400

    def test_months_means_30d(self, frozen_time):
        # documented behaviour: 'm' = month (30 days), not minutes
        assert hn.parse_duration("3m") == FROZEN_NOW - 3 * 30 * 86400

    def test_years(self, frozen_time):
        assert hn.parse_duration("1y") == FROZEN_NOW - 365 * 86400

    def test_case_insensitive(self, frozen_time):
        assert hn.parse_duration("7D") == hn.parse_duration("7d")

    def test_whitespace_tolerated(self, frozen_time):
        assert hn.parse_duration("  7d  ") == hn.parse_duration("7d")

    def test_internal_whitespace_tolerated(self, frozen_time):
        assert hn.parse_duration("7 d") == hn.parse_duration("7d")


class TestParseDurationAbsolute:
    def test_iso_date(self):
        assert hn.parse_duration("2024-01-15") == int(
            datetime(2024, 1, 15, tzinfo=timezone.utc).timestamp()
        )

    def test_unix_epoch_passthrough(self):
        assert hn.parse_duration("1700000000") == 1_700_000_000

    def test_invalid_format_raises(self):
        with pytest.raises(ValueError, match="invalid duration"):
            hn.parse_duration("garbage")

    def test_invalid_unit_raises(self):
        with pytest.raises(ValueError, match="invalid duration"):
            hn.parse_duration("7x")

    def test_slash_date_rejected(self):
        with pytest.raises(ValueError):
            hn.parse_duration("2024/01/15")

    def test_invalid_calendar_date_has_clear_error(self):
        with pytest.raises(ValueError, match="invalid date"):
            hn.parse_duration("2024-99-99")


class TestCleanHtml:
    def test_decodes_named_entities(self):
        assert hn.clean_html("a &amp; b") == "a & b"

    def test_decodes_hex_entities(self):
        assert hn.clean_html("it&#x27;s") == "it's"

    def test_decodes_numeric_entities(self):
        assert hn.clean_html("a&#62;b") == "a>b"

    def test_strips_simple_tags(self):
        assert hn.clean_html("<p>hello</p>") == "hello"

    def test_strips_tag_with_attributes(self):
        assert hn.clean_html('<a href="https://x">link</a>') == "link"

    def test_strips_self_closing(self):
        assert hn.clean_html("foo<br/>bar") == "foo bar"

    def test_collapses_whitespace(self):
        assert hn.clean_html("a   b\n\nc\t\td") == "a b c d"

    def test_combined_entities_and_tags(self):
        assert hn.clean_html("<p>foo &amp; bar</p><br><p>baz</p>") == "foo & bar baz"

    def test_preserves_escaped_angle_bracket_text(self):
        assert hn.clean_html("<p>Use &lt;div&gt; here</p>") == "Use <div> here"

    def test_strips_leading_trailing_ws(self):
        assert hn.clean_html("   foo  ") == "foo"

    def test_empty_string_returns_empty(self):
        assert hn.clean_html("") == ""

    def test_none_passes_through(self):
        assert hn.clean_html(None) is None

    def test_no_html_unchanged(self):
        assert hn.clean_html("plain text") == "plain text"


class TestResolveItemId:
    def test_pure_numeric(self):
        assert hn.resolve_item_id("12345") == "12345"

    def test_url_with_id_first_param(self):
        assert hn.resolve_item_id(
            "https://news.ycombinator.com/item?id=48243293"
        ) == "48243293"

    def test_url_with_id_not_first_param(self):
        assert hn.resolve_item_id(
            "https://news.ycombinator.com/item?p=2&id=48243293"
        ) == "48243293"

    def test_invalid_input_exits_5(self, capsys):
        with pytest.raises(SystemExit) as exc:
            hn.resolve_item_id("not-an-id")
        assert exc.value.code == 5
        err = capsys.readouterr().err
        assert "could not extract item ID" in err
