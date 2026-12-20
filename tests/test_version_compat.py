from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.database.dao_ext import WorkshopCacheDAO
from backend.load_order.import_check import _replacement_rule_matches
from backend.managers.mgr_rules import RuleManager
from backend.managers.mgr_workshop_db import WorkshopDBManager
from backend.utils.versioning import (
    filter_native_rules_by_version,
    is_version_requirement_compatible,
    parse_version_tuple,
    score_version_support,
    select_effective_version,
    version_preference_key,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.7.5041 rev1065", (1, 7)),
        ("1.6.4633", (1, 6)),
        ("v1.10", (1, 10)),
        ("1.10", (1, 10)),
        ("1", (1, 0)),
        ("all", None),
        ("", None),
        (None, None),
        ("Weird", None),
    ],
)
def test_parse_version_tuple(raw, expected):
    assert parse_version_tuple(raw) == expected


@pytest.mark.parametrize(
    ("current", "requirements", "expected"),
    [
        ("1.7.5041 rev1065", ["1.6"], "1.6"),
        ("1.7", ["1.8"], None),
        ("1.7", ["1.6", "1.7"], "1.7"),
        ("1.7", ["1.7", "1.6"], "1.7"),
        ("1.7", ["1.6", "1.8"], "1.6"),
        ("1.7", ["1.6.4633", "1.5.9999", "1.8"], "1.6"),
        ("1.7", ["v1.6", "1.8"], "1.6"),
        ("1.7", ["all"], "all"),
        ("1.7", ["ALL"], "all"),
        ("1.7", ["1.6", " all "], "all"),
        ("1.7", [], "all"),
        ("1.7", [""], "all"),
        ("1.7", None, None),
        ("", ["1.6"], "all"),
        (None, ["1.6"], "all"),
        ("bad", ["1.6"], "all"),
        ("", [], "all"),
        ("bad", ["all"], "all"),
        ("1.10", ["1.9"], "1.9"),
        ("1.7", ["1.10"], None),
        ("1.7", ["1.9", "weird"], None),
        ("1.7", "1.6", "1.6"),
    ],
)
def test_select_effective_version_matrix(current, requirements, expected):
    assert select_effective_version(current, requirements) == expected


@pytest.mark.parametrize(
    ("current", "requirements", "expected"),
    [
        ("", ["1.6"], None),
        ("bad", ["1.6"], None),
        ("", ["all"], "all"),
        ("", [], "all"),
        ("1.7", ["1.6"], "1.6"),
        ("1.7", ["1.8"], None),
        ("1.7", None, None),
    ],
)
def test_select_effective_version_strict_unknown_current(current, requirements, expected):
    assert select_effective_version(current, requirements, unknown_current_compatible=False) == expected


@pytest.mark.parametrize(
    ("current", "requirements", "kwargs", "expected"),
    [
        ("1.7", ["1.7"], {}, True),
        ("1.7", ["1.6"], {}, True),
        ("1.7", ["1.8"], {}, False),
        ("1.7", [], {}, True),
        ("1.7", ["all"], {}, True),
        ("1.7", None, {}, False),
        ("", ["1.6"], {}, True),
        ("", ["1.6"], {"unknown_current_compatible": False}, False),
        ("", [], {"unknown_current_compatible": False}, True),
        ("bad", ["all"], {"unknown_current_compatible": False}, True),
    ],
)
def test_is_version_requirement_compatible(current, requirements, kwargs, expected):
    assert is_version_requirement_compatible(current, requirements, **kwargs) is expected


@pytest.mark.parametrize(
    ("current", "candidates", "expected"),
    [
        ("1.7", ["1.7"], (3, 1, 7, 1)),
        ("1.7", ["1.6", "1.7"], (3, 1, 7, 2)),
        ("1.7", ["1.7", "1.8"], (3, 1, 8, 2)),
        ("1.7", ["1.6"], (2, 1, 6, 1)),
        ("1.7", ["1.5"], (2, 1, 5, 1)),
        ("1.7", ["1.6", "1.8"], (2, 1, 8, 2)),
        ("1.7", ["1.8"], (1, 1, 8, 1)),
        ("1.7", ["1.10"], (1, 1, 10, 1)),
        ("1.10", ["1.9"], (2, 1, 9, 1)),
        ("1.7", ["1.9"], (1, 1, 9, 1)),
        ("1.7", [], (1, -1, -1, 0)),
        ("1.7", None, (1, -1, -1, 0)),
        ("1.7", [""], (1, -1, -1, 0)),
        ("", ["1.6"], (0, 1, 6, 1)),
        ("bad", ["1.6"], (0, 1, 6, 1)),
    ],
)
def test_version_preference_key_four_tiers(current, candidates, expected):
    assert version_preference_key(current, candidates) == expected


def test_version_preference_key_ordering_and_within_tier():
    exact = version_preference_key("1.7", ["1.7"])
    inherited_16 = version_preference_key("1.7", ["1.6"])
    inherited_15 = version_preference_key("1.7", ["1.5"])
    higher_only = version_preference_key("1.7", ["1.8"])
    other = version_preference_key("1.7", ["weird"])
    assert exact > inherited_16 > higher_only > other
    assert inherited_16 > inherited_15
    assert higher_only > other


def test_score_version_support_keeps_legacy_exact_semantics():
    assert score_version_support("1.7", ["1.7"]) == 2
    assert score_version_support("1.7.5041 rev1065", ["1.7"]) == 2
    assert score_version_support("1.7", ["1.6"]) == 0
    assert score_version_support("1.7", []) == 1
    assert score_version_support("1.7", None) == 1
    assert score_version_support("1.6", ["1.7"]) == 0


def _native_rule(package_id, requirement):
    return {"package_id": package_id, "version_requirement": requirement}


def test_filter_native_rules_exact_prefers_only_current_and_unconditional():
    rules = [
        _native_rule("dep.old16", ["1.6"]),
        _native_rule("dep.exact17", ["1.7"]),
        _native_rule("dep.future18", ["1.8"]),
        _native_rule("dep.all", ["all"]),
        _native_rule("dep.empty", []),
        _native_rule("dep.none", None),
    ]
    selected = filter_native_rules_by_version("1.7.5041 rev1065", rules)
    assert [rule["package_id"] for rule in selected] == ["dep.exact17", "dep.all", "dep.empty"]
    assert selected[0]["version_requirement"] == ["1.7"]


def test_filter_native_rules_inherits_nearest_lower_when_no_exact():
    rules = [
        _native_rule("dep.old15", ["1.5"]),
        _native_rule("dep.old16", ["1.6"]),
        _native_rule("dep.future18", ["1.8"]),
        _native_rule("dep.all", ["all"]),
    ]
    selected = filter_native_rules_by_version("1.7.5041 rev1065", rules)
    assert [rule["package_id"] for rule in selected] == ["dep.old16", "dep.all"]


def test_filter_native_rules_numeric_segments_and_mixed_declarations():
    inherited = [
        _native_rule("dep.19", ["1.9"]),
        _native_rule("dep.111", ["1.11"]),
    ]
    assert [rule["package_id"] for rule in filter_native_rules_by_version("1.10", inherited)] == ["dep.19"]

    exact = [
        _native_rule("dep.110", ["1.10"]),
        _native_rule("dep.19", ["1.9"]),
        _native_rule("dep.17", ["1.7"]),
    ]
    assert [rule["package_id"] for rule in filter_native_rules_by_version("1.10.1", exact)] == ["dep.110"]

    mixed = [_native_rule("dep.mixed", ["1.6", "1.8"])]
    assert filter_native_rules_by_version("1.7", mixed) == mixed


def test_filter_native_rules_unknown_or_missing_current():
    rules = [
        _native_rule("dep.16", ["1.6"]),
        _native_rule("dep.all", ["all"]),
        _native_rule("dep.empty", []),
        _native_rule("dep.none", None),
    ]
    assert filter_native_rules_by_version("", rules) == rules
    assert filter_native_rules_by_version(None, rules) == rules
    assert [rule["package_id"] for rule in filter_native_rules_by_version("Weird", rules)] == ["dep.all", "dep.empty"]
    assert filter_native_rules_by_version("1.7", []) == []


def _fake_rule_manager(current_version):
    manager = object.__new__(RuleManager)
    manager.context = SimpleNamespace(game_version=current_version)
    manager.settings = {
        "community_mod_rules_enabled": True,
        "user_mod_rules_enabled": True,
        "dynamic_rules_enabled": True,
        "workshop_mod_rules_enabled": True,
        "excluded_community_mods": [],
        "excluded_user_mods": [],
        "excluded_workshop_mods": [],
        "rule_source_priority": ["user", "native", "community", "dynamic", "workshop"],
    }
    manager.community_rules = {}
    manager.user_mod_rules = {}
    manager.user_dynamic_rules = []
    manager.workshop_rules_cache = {}
    manager.builtin_rules = {}
    return manager


def test_rule_manager_is_version_compatible_unknown_and_inherited():
    assert _fake_rule_manager("")._is_version_compatible(["1.8"]) is True
    assert _fake_rule_manager(None)._is_version_compatible(["1.8"]) is True
    manager = _fake_rule_manager("1.7.5041 rev1065")
    assert manager._is_version_compatible(None) is False
    assert manager._is_version_compatible(["1.6"]) is True
    assert manager._is_version_compatible(["1.8"]) is False
    assert manager._is_version_compatible(["all"]) is True
    assert manager._is_version_compatible([]) is True


def test_rule_manager_effective_native_rules_are_field_level_filtered():
    manager = _fake_rule_manager("1.7.5041 rev1065")
    manager.community_rules = {
        "author.demo": {"loadAfter": {"comm.unfiltered": {"name": "Community"}}}
    }
    mod_data = {
        "package_id": "author.demo",
        "dependencies_mods": [
            _native_rule("dep.old16", ["1.6"]),
            _native_rule("dep.exact17", ["1.7"]),
            _native_rule("dep.future18", ["1.8"]),
            _native_rule("dep.all", ["all"]),
            _native_rule("dep.empty", []),
            {"package_id": "dep.none", "version_requirement": None},
            "dep.string",
        ],
    }
    rules = manager.get_effective_mod_rules("author.demo", mod_data)
    effective_dependencies = {rule["target_id"]: rule for rule in rules["dependencies"]}
    assert set(effective_dependencies) == {"dep.exact17", "dep.all", "dep.empty", "dep.string"}
    assert effective_dependencies["dep.exact17"]["source"]["type"] == "native"
    assert effective_dependencies["dep.exact17"]["source"]["detail"] == {"versions": ["1.7"]}
    assert any(rule["target_id"] == "comm.unfiltered" for rule in rules["load_after"])


def test_rule_manager_effective_native_rules_inherit_nearest_lower():
    manager = _fake_rule_manager("1.7")
    mod_data = {
        "package_id": "author.demo",
        "load_after_mods": [
            _native_rule("dep.old15", ["1.5"]),
            _native_rule("dep.old16", ["1.6"]),
            _native_rule("dep.future18", ["1.8"]),
            _native_rule("dep.all", ["all"]),
        ],
    }
    rules = manager.get_effective_mod_rules("author.demo", mod_data)
    assert {rule["target_id"] for rule in rules["load_after"]} == {"dep.old16", "dep.all"}


def test_rule_manager_effective_native_rules_unknown_current_allows_all():
    manager = _fake_rule_manager("")
    mod_data = {
        "package_id": "author.demo",
        "incompatible_mods": [
            _native_rule("dep.future18", ["1.8"]),
            _native_rule("dep.none", None),
        ],
    }
    rules = manager.get_effective_mod_rules("author.demo", mod_data)
    assert {rule["target_id"] for rule in rules["incompatible"]} == {"dep.future18", "dep.none"}


@pytest.mark.parametrize(
    ("current", "new_versions", "expected"),
    [
        ("1.7.5041 rev1065", ["1.6"], True),
        ("1.7", ["1.8"], False),
        ("1.7", [], True),
        ("", ["1.6"], False),
        ("1.7", ["1.6", "1.8"], True),
        ("1.7", ["all"], True),
    ],
)
def test_replacement_rule_matches(current, new_versions, expected):
    assert _replacement_rule_matches({"new_versions": new_versions}, current) is expected


def test_replacement_rule_matches_none_rule():
    assert _replacement_rule_matches(None, "1.7") is False


def _replacement_record(versions):
    return SimpleNamespace(new_workshop_id="3333333333", new_name="Replacement Mod", new_versions=versions)


@pytest.mark.parametrize(
    ("current", "versions", "expected"),
    [
        ("1.7.5041 rev1065", ["1.6"], True),
        ("1.7.5041 rev1065", ["1.8"], False),
        ("1.7.5041 rev1065", [], True),
        ("", ["1.6"], False),
        ("", [], True),
        ("1.6.4633", ["1.7"], False),
    ],
)
def test_dao_and_workshop_manager_replacement_suggestions(current, versions, expected):
    record = _replacement_record(versions)
    with patch("backend.database.dao_ext.ModReplacement.get_or_none", return_value=record):
        dao_result = WorkshopCacheDAO.get_replacement_suggestion("old.package", current)
    with patch("backend.managers.mgr_workshop_db.ModReplacement.get_or_none", return_value=record):
        manager = object.__new__(WorkshopDBManager)
        db_result = manager.check_replacement("old.package", current)
    if expected:
        assert dao_result == {"new_workshop_id": "3333333333", "new_name": "Replacement Mod"}
        assert db_result is not None
        assert db_result["type"] == "instead"
        assert db_result["new_id"] == "3333333333"
        assert db_result["new_name"] == "Replacement Mod"
        assert "Replacement Mod" in db_result["message"]
    else:
        assert dao_result is None
        assert db_result is None


def test_dao_and_workshop_manager_replacement_missing_rule():
    with patch("backend.database.dao_ext.ModReplacement.get_or_none", return_value=None):
        assert WorkshopCacheDAO.get_replacement_suggestion("old.package", "1.7") is None
    with patch("backend.managers.mgr_workshop_db.ModReplacement.get_or_none", return_value=None):
        manager = object.__new__(WorkshopDBManager)
        assert manager.check_replacement("old.package", "1.7") is None
