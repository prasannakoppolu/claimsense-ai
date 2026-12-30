"""The runbook's helper scripts: add a user, update the policy corpus."""

import json
import shutil

import pytest

from scripts.add_user import add_user
from scripts.update_corpus import CURRENT, check


@pytest.fixture
def users_file(tmp_path):
    path = tmp_path / "users.json"
    path.write_text(json.dumps([{"user_id": "ADJ-101", "role": "ADJUSTER", "regions": ["CENTRAL"]}]))
    return path


def test_add_user_writes_a_valid_user(users_file):
    add_user(users_file, "ADJ-404", "ADJUSTER", ["NORTH"])
    assert {"user_id": "ADJ-404", "role": "ADJUSTER", "regions": ["NORTH"]} in json.loads(users_file.read_text())


@pytest.mark.parametrize(
    ("user_id", "role", "regions", "why"),
    [
        ("ADJ-101", "ADJUSTER", ["CENTRAL"], "already exists"),
        ("SUP-404", "ADJUSTER", ["CENTRAL"], "must start with ADJ-"),
        ("ADJ-4044", "ADJUSTER", ["CENTRAL"], "must look like"),
        ("ADJ-404", "ADJUSTER", [], "at least one region"),
        ("AUD-404", "AUDITOR", ["CENTRAL"], "auditors have no regions"),
        ("ADJ-404", "ADJUSTER", ["MARS"], "unknown regions"),
    ],
)
def test_add_user_refuses_invalid_users(users_file, user_id, role, regions, why):
    with pytest.raises(ValueError, match=why):
        add_user(users_file, user_id, role, regions)


def _wording(tmp_path, version="PM-2027.1", drop=(), change=None):
    data = json.loads(CURRENT.read_text())
    data["wording_version"] = version
    data["clauses"] = [c for c in data["clauses"] if c["clause_id"] not in drop]
    for c in data["clauses"]:
        c["wording_version"] = version
        if change and c["clause_id"] == change:
            c["text"] += " Revised 2027."
    path = tmp_path / "new.json"
    path.write_text(json.dumps(data))
    return path


def test_new_wording_version_with_a_changed_clause_is_accepted(tmp_path):
    problems, diff = check(_wording(tmp_path, change="PM-2.2"))
    assert problems == [] and diff["changed"] == ["PM-2.2"] and diff["to_version"] == "PM-2027.1"


def test_same_version_is_refused(tmp_path):
    problems, _ = check(_wording(tmp_path, version="PM-2026.1"))
    assert any("already installed" in p for p in problems)


def test_removing_a_clause_the_rules_depend_on_is_refused(tmp_path):
    problems, _ = check(_wording(tmp_path, drop=("PM-1.2",)))
    assert any("PM-1.2 was removed but is used by decision rules" in p for p in problems)


def test_removing_a_clause_the_eval_suite_depends_on_is_refused(tmp_path):
    problems, _ = check(_wording(tmp_path, drop=("PM-4.3",)))
    assert any("PM-4.3 was removed but is used by evaluation cases" in p for p in problems)


def test_invalid_file_is_refused(tmp_path):
    bad = tmp_path / "bad.json"
    shutil.copy(CURRENT, bad)
    bad.write_text(bad.read_text().replace('"clause_id": "PM-2.1"', '"clause_id": "not an id"'))
    problems, _ = check(bad)
    assert problems and "not a valid wording export" in problems[0]


def test_add_user_accepts_directory_user_names(users_file):
    add_user(users_file, "heidi", "ADJUSTER", ["SOUTH"])
    assert {"user_id": "heidi", "role": "ADJUSTER", "regions": ["SOUTH"]} in json.loads(users_file.read_text())


@pytest.mark.parametrize("user_id", ["Heidi", "h", "heidi smith", "ADJ-12"])
def test_add_user_refuses_malformed_user_names(users_file, user_id):
    with pytest.raises(ValueError, match="must look like"):
        add_user(users_file, user_id, "ADJUSTER", ["SOUTH"])


def test_cognito_groups_for_each_user():
    from scripts.aws.create_users import groups_for

    assert groups_for({"user_id": "alice", "role": "ADJUSTER", "regions": ["SOUTH"]}) == [
        "role-ADJUSTER",
        "region-SOUTH",
    ]
    assert groups_for({"user_id": "grace", "role": "AUDITOR", "regions": []}) == ["role-AUDITOR"]
    with pytest.raises(ValueError, match="auditors have no regions"):
        groups_for({"user_id": "x", "role": "AUDITOR", "regions": ["SOUTH"]})
    with pytest.raises(ValueError, match="unknown role"):
        groups_for({"user_id": "x", "role": "ROOT", "regions": []})
