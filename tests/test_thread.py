"""Tests for the `thread` subcommand: tree pruning, capping, branch selection."""
import argparse
import copy

import pytest

import hn


def make_thread_args(**overrides) -> argparse.Namespace:
    defaults = dict(
        cmd="thread",
        item="1",
        depth=None,
        max_comments=None,
        min_score=None,
        strict=False,
        top=None,
        no_strip_html=False,
        pretty=False,
    )
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def make_tree() -> dict:
    """Fixture tree:

        story 1 (100pts)
        ├── 2 "a" 10pts  "<p>top1</p>"
        │   ├── 4 "c" null  "deep1"
        │   │   └── 6 "e" 5pts  "deeper"
        │   └── 5 "d" 2pts  "deep2"
        └── 3 "b" null  "top2"
    """
    return {
        "id": 1, "type": "story", "title": "Root", "text": None,
        "author": "story_author", "points": 100,
        "children": [
            {"id": 2, "type": "comment", "author": "a", "points": 10,
             "text": "<p>top1</p>", "children": [
                 {"id": 4, "type": "comment", "author": "c", "points": None,
                  "text": "deep1", "children": [
                      {"id": 6, "type": "comment", "author": "e", "points": 5,
                       "text": "deeper", "children": []},
                  ]},
                 {"id": 5, "type": "comment", "author": "d", "points": 2,
                  "text": "deep2", "children": []},
             ]},
            {"id": 3, "type": "comment", "author": "b", "points": None,
             "text": "top2", "children": []},
        ],
    }


def collect_ids(node: dict) -> set:
    out = {node["id"]}
    for c in node.get("children") or []:
        out |= collect_ids(c)
    return out


class TestCountDescendants:
    def test_no_children_key(self):
        assert hn.count_descendants({}) == 0

    def test_empty_children_list(self):
        assert hn.count_descendants({"children": []}) == 0

    def test_single_child(self):
        assert hn.count_descendants({"children": [{"children": []}]}) == 1

    def test_nested(self):
        assert hn.count_descendants(make_tree()) == 5

    def test_null_children(self):
        assert hn.count_descendants({"children": None}) == 0


class TestPruneTreeDepth:
    def test_unlimited_keeps_all(self):
        tree = make_tree()
        hn.prune_tree(tree, None, None, False, False)
        assert hn.count_descendants(tree) == 5

    def test_depth_zero_drops_all_comments(self):
        tree = make_tree()
        hn.prune_tree(tree, 0, None, False, False)
        assert tree["children"] == []

    def test_depth_one_keeps_top_level_only(self):
        tree = make_tree()
        hn.prune_tree(tree, 1, None, False, False)
        assert len(tree["children"]) == 2
        for c in tree["children"]:
            assert c["children"] == []

    def test_depth_two(self):
        tree = make_tree()
        hn.prune_tree(tree, 2, None, False, False)
        # depth 2: story + comment + comment-of-comment; node 6 (depth 3) gone
        assert 6 not in collect_ids(tree)
        assert 4 in collect_ids(tree)


class TestPruneTreeMinScore:
    def test_null_kept_by_default(self):
        tree = make_tree()
        hn.prune_tree(tree, None, 5, strict=False, strip_html=False)
        ids = collect_ids(tree)
        assert 5 not in ids       # 2pts < 5 → dropped
        assert 3 in ids           # null → kept
        assert 4 in ids           # null → kept
        assert 6 in ids           # 5pts ≥ 5 → kept
        assert 2 in ids           # 10pts ≥ 5 → kept

    def test_strict_drops_null(self):
        tree = make_tree()
        hn.prune_tree(tree, None, 5, strict=True, strip_html=False)
        ids = collect_ids(tree)
        assert 3 not in ids       # null dropped in strict
        # 4 was null too — dropped — and dropping 4 takes 6 with it
        assert 4 not in ids
        assert 6 not in ids
        assert 5 not in ids
        assert 2 in ids

    def test_no_threshold_no_filter(self):
        tree = make_tree()
        hn.prune_tree(tree, None, None, False, False)
        assert hn.count_descendants(tree) == 5


class TestPruneTreeHtml:
    def test_strip_html_on_text_fields(self):
        tree = make_tree()
        hn.prune_tree(tree, None, None, False, strip_html=True)
        node2 = next(c for c in tree["children"] if c["id"] == 2)
        assert node2["text"] == "top1"

    def test_no_strip_keeps_raw(self):
        tree = make_tree()
        hn.prune_tree(tree, None, None, False, strip_html=False)
        node2 = next(c for c in tree["children"] if c["id"] == 2)
        assert node2["text"] == "<p>top1</p>"


class TestCapTotalComments:
    def test_zero_strips_all(self):
        tree = make_tree()
        hn.cap_total_comments(tree, 0)
        assert tree["children"] == []

    def test_cap_three(self):
        tree = make_tree()
        hn.cap_total_comments(tree, 3)
        assert hn.count_descendants(tree) == 3

    def test_cap_above_total_keeps_all(self):
        tree = make_tree()
        hn.cap_total_comments(tree, 100)
        assert hn.count_descendants(tree) == 5

    def test_bfs_keeps_breadth_first(self):
        """BFS should keep all top-level before any second-level."""
        tree = make_tree()
        hn.cap_total_comments(tree, 2)
        # both top-level (ids 2 and 3) should survive before any depth-2 node
        top_ids = {c["id"] for c in tree["children"]}
        assert top_ids == {2, 3}


class TestKeepTopBranches:
    def test_picks_largest(self):
        tree = make_tree()
        # node-2 subtree has 3 descendants; node-3 has 0 → keep 2 with N=1
        hn.keep_top_branches(tree, 1)
        assert len(tree["children"]) == 1
        assert tree["children"][0]["id"] == 2

    def test_keeps_all_when_n_exceeds(self):
        tree = make_tree()
        hn.keep_top_branches(tree, 10)
        assert {c["id"] for c in tree["children"]} == {2, 3}

    def test_zero_drops_all(self):
        tree = make_tree()
        hn.keep_top_branches(tree, 0)
        assert tree["children"] == []


class TestCmdThread:
    def test_basic_fetch(self, monkeypatch):
        monkeypatch.setattr(hn, "http_get_json", lambda url: copy.deepcopy(make_tree()))
        result = hn.cmd_thread(make_thread_args(item="1"))
        assert result["id"] == 1
        assert hn.count_descendants(result) == 5

    def test_resolves_url_to_id_in_request(self, monkeypatch):
        seen = {}

        def fake_get(url):
            seen["url"] = url
            return copy.deepcopy(make_tree())

        monkeypatch.setattr(hn, "http_get_json", fake_get)
        hn.cmd_thread(
            make_thread_args(item="https://news.ycombinator.com/item?id=99999")
        )
        assert "/items/99999" in seen["url"]

    def test_combined_filters(self, monkeypatch):
        monkeypatch.setattr(hn, "http_get_json", lambda url: copy.deepcopy(make_tree()))
        result = hn.cmd_thread(
            make_thread_args(item="1", depth=2, top=1, max_comments=2)
        )
        # top=1 → only node-2 branch; depth=2 → drops node-6; max=2 caps total
        assert hn.count_descendants(result) <= 2
        assert 3 not in collect_ids(result)  # other branch gone (top=1)

    def test_invalid_response_exits_6(self, monkeypatch, capsys):
        monkeypatch.setattr(hn, "http_get_json", lambda url: {"oops": True})
        with pytest.raises(SystemExit) as exc:
            hn.cmd_thread(make_thread_args(item="1"))
        assert exc.value.code == 6
        import json
        err = json.loads(capsys.readouterr().err)
        assert "not found" in err["error"]
