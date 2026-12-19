"""Unit tests for User restrictions property."""

from flask import Flask, session
import pytest

from lagniappe.core.definitions import Restriction
from lagniappe.core.properties import user_restrictions as user_restrictions_module
from testing.utility.mock_restrictions import MockRestrictions
from testing.utility.test_entities import TestEntities


def _expected(value):
    return Restriction.UNRESTRICTED if value is False else value


def _reset_restrictions(user):
    restrictions = user.properties.restrictions
    restrictions.unset()
    restrictions._state = None
    restrictions._permission_details = {}
    restrictions._value_details = {}
    return restrictions


def _app():
    app = Flask(__name__)
    app.secret_key = "testing-secret"
    return app


@pytest.mark.unit
def test_restrictions(get_permissions_test_data):
    """Test restrictions property for various user permission configurations.

    Covers:
    - Site owner gets ["forms", "models", "users"] and search returns False
    - User with general permissions gets those in restrictions
    - User with specific permissions only gets those hashes
    - Mixed general and specific permissions
    - can_assign with USERS ASSIGN or group ASSIGN

    Entity details for facet resolution come from :class:`MockRestrictions`
    (same shape as ``cache.get_details_by_hash``), reusable in e2e.
    """
    with MockRestrictions().patch_cache():
        users, _ = get_permissions_test_data()
        assert users

        for user in users:
            expected = user.test_spec["expected"]

            restrictions = user.properties.restrictions.value
            assert sorted(restrictions) == sorted(expected["restrictions"]), (
                f"{user.name}: restrictions = {restrictions}, "
                f"expected {expected['restrictions']}"
            )

            assert user.properties.restrictions.search == _expected(
                expected["search"]
            ), (
                f"{user.name}: search = {user.properties.restrictions.search}, "
                f"expected {expected['search']}"
            )

            user_assign_val = user.properties.restrictions.user_assign_restrictions
            exp_user_assign = _expected(expected["user_assign"])
            if isinstance(user_assign_val, list) and isinstance(exp_user_assign, list):
                assert sorted(user_assign_val) == sorted(exp_user_assign), (
                    f"{user.name}: user_assign = {user_assign_val}, "
                    f"expected {exp_user_assign}"
                )
            else:
                assert user_assign_val == exp_user_assign, (
                    f"{user.name}: user_assign = {user_assign_val}, "
                    f"expected {exp_user_assign}"
                )
            category_edit_val = user.properties.restrictions.category_edit_restrictions
            exp_category_edit = _expected(expected["category_edit"])
            if isinstance(category_edit_val, list) and isinstance(
                exp_category_edit, list
            ):
                assert sorted(category_edit_val) == sorted(exp_category_edit), (
                    f"{user.name}: category_edit = {category_edit_val}, "
                    f"expected {exp_category_edit}"
                )
            else:
                assert category_edit_val == exp_category_edit, (
                    f"{user.name}: category_edit = {category_edit_val}, "
                    f"expected {exp_category_edit}"
                )
            task_val = user.properties.restrictions.task
            exp_task = _expected(expected["task"])
            if isinstance(task_val, list) and isinstance(exp_task, list):
                assert sorted(task_val) == sorted(exp_task), (
                    f"{user.name}: task = {task_val}, expected {exp_task}"
                )
            else:
                assert task_val == exp_task, (
                    f"{user.name}: task = {task_val}, expected {exp_task}"
                )

            page_val = user.properties.restrictions.page
            exp_page = _expected(expected["page"])
            if isinstance(page_val, list) and isinstance(exp_page, list):
                assert sorted(page_val) == sorted(exp_page), (
                    f"{user.name}: page = {page_val}, expected {exp_page}"
                )
            else:
                assert page_val == exp_page, (
                    f"{user.name}: page = {page_val}, expected {exp_page}"
                )

            form_val = user.properties.restrictions.form
            exp_form = _expected(expected["form"])
            if isinstance(form_val, list) and isinstance(exp_form, list):
                assert sorted(form_val) == sorted(exp_form), (
                    f"{user.name}: form = {form_val}, expected {exp_form}"
                )
            else:
                assert form_val == exp_form, (
                    f"{user.name}: form = {form_val}, expected {exp_form}"
                )

            users_val = user.properties.restrictions.users
            exp_users = _expected(expected["users"])
            if isinstance(users_val, list) and isinstance(exp_users, list):
                assert sorted(users_val) == sorted(exp_users), (
                    f"{user.name}: users = {users_val}, expected {exp_users}"
                )
            else:
                assert users_val == exp_users, (
                    f"{user.name}: users = {users_val}, expected {exp_users}"
                )


@pytest.mark.unit
def test_restrictions_only_project_permissions_that_imply_view():
    user = TestEntities.get(
        "USER",
        {
            "name": "Explicit Denial User",
            "hash": "explicit-denial-user",
            "page": {"name": "Own Page", "hash": "own-page"},
            "permissions": {
                "forms": "NONE",
                "cat-denied": "RESTRICTED",
                "own-page": "EDIT",
                "page-view": "VIEW",
                "page-edit": "EDIT",
                "public": "TRUE",
            },
        },
    )

    with MockRestrictions().patch_cache():
        restrictions = user.properties.restrictions
        expected = ["own-page", "page-edit", "page-view"]

        assert restrictions.value == expected
        assert restrictions.search == expected
        assert restrictions.form == expected


@pytest.mark.unit
@pytest.mark.parametrize("owner", [False, True])
def test_administrator_search_membership_bypasses_restrictions(monkeypatch, owner):
    administrator = TestEntities.get(
        "USER",
        {
            "name": "Additional Administrator",
            "hash": "additional-administrator",
            "page": {"name": "Administrator Page", "hash": "admin-page"},
            "owner": owner,
        },
    )
    administrator.is_admin = True
    monkeypatch.setattr(user_restrictions_module, "current_user", administrator)

    with _app().test_request_context("/"), MockRestrictions().patch_cache():
        restrictions = administrator.properties.restrictions

        assert restrictions.search is Restriction.UNRESTRICTED
        assert restrictions.belongs_to is Restriction.BELONGS_TO_ALL
        assert restrictions.user_message_restrictions is Restriction.UNRESTRICTED
        assert not Restriction.is_unrestricted(Restriction.BELONGS_TO_ALL)
        assert session["restrictions"]["belongs_to"] == "BELONGS_TO_ALL"
        assert session["restrictions"]["search"] == "UNRESTRICTED"

        _reset_restrictions(administrator)
        monkeypatch.setattr(
            restrictions, "_create",
            lambda: pytest.fail("administrator marker should hydrate from its session"),
        )
        assert restrictions.belongs_to is Restriction.BELONGS_TO_ALL
        assert restrictions.search is Restriction.UNRESTRICTED


@pytest.mark.unit
@pytest.mark.parametrize("field,value", [
    ("belongs_to", "UNRESTRICTED"),
    ("belongs_to", {"unexpected": True}),
    ("search", "BELONGS_TO_ALL"),
    ("search", "BELONGS_TO_NONE"),
])
def test_restriction_session_markers_validate_their_own_scope(field, value):
    administrator = TestEntities.get("USER", {
        "name": "Marker Administrator", "hash": "markeradministrator",
        "page": {"name": "Administrator Page", "hash": "markerpage"},
    })
    administrator.is_admin = True
    with MockRestrictions().patch_cache():
        restrictions = administrator.properties.restrictions
        assert restrictions.belongs_to is Restriction.BELONGS_TO_ALL
    blob = restrictions._session_blob()

    restored = restrictions._deserialize_session_state(blob)
    assert restored["belongs_to"] is Restriction.BELONGS_TO_ALL
    assert restored["search"] is Restriction.UNRESTRICTED
    assert restrictions._deserialize_session_state({**blob, field: value}) is None
    assert restrictions._deserialize_session_state({**blob, "fingerprint": "stale"}) is None
    assert restrictions._deserialize_session_state({
        **blob, "version": restrictions._session_version - 1, "belongs_to": [],
    }) is None
    assert restrictions._deserialize_session_state({
        **blob, "version": restrictions._session_version - 1, "belongs_to": ["none"],
    }) is None


@pytest.mark.unit
def test_restrictions_session_blob_and_fingerprint(monkeypatch):
    user = TestEntities.get(
        "USER",
        {
            "name": "Session Restricted User",
            "hash": "session-user",
            "page": {"name": "Session Page", "hash": "session-page"},
            "permissions": {
                "cat001": "RESTRICTED",
                "page001": "EDIT",
                "session-page": "EDIT",
            },
        },
    )
    monkeypatch.setattr(user_restrictions_module, "current_user", user)
    owner_projection_calls = []
    monkeypatch.setattr(
        user_restrictions_module.cache,
        "get_owner_projection",
        lambda: owner_projection_calls.append(True)
        or {
            "key": "owner-key",
            "allow_messages_and_mentions": True,
        },
    )

    with _app().test_request_context("/"):
        session["restrictions"] = ["invalid-current-blob"]

        with MockRestrictions(
            kind_overrides={
                "page001": {
                    "hash": "page001",
                    "kind": "page",
                    "requires": ["cat001"],
                },
                "session-page": {
                    "hash": "session-page",
                    "kind": "page",
                    "requires": [],
                },
            }
        ).patch_cache() as details:
            restrictions = user.properties.restrictions
            assert restrictions.value == ["page001", "session-page"]
            assert restrictions.unrestricted_pages(
                TestEntities.get("CATEGORY", {"name": "Cat", "hash": "cat001"})
            ) == ["page001"]
            capabilities = restrictions.ai_action_capabilities
            assert capabilities["can_update_pages"] is True
            assert capabilities["can_update_tasks"] is True

        blob = session["restrictions"]
        assert blob["version"] == restrictions._session_version
        assert blob["task"] == ["page001", "session-page"]
        assert blob["belongs_to"] == "BELONGS_TO_NONE"
        assert restrictions.belongs_to is Restriction.BELONGS_TO_NONE
        assert not Restriction.is_unrestricted(Restriction.BELONGS_TO_NONE)
        assert blob["can_initiate_messages"] is True
        assert restrictions.can_initiate_messages is True
        assert owner_projection_calls == [True]
        assert "fingerprint" in blob
        assert "ai_action_capabilities" not in blob
        assert "can_use_ai_tools" not in blob
        assert "can_assign" not in blob
        assert "can_create_pages" not in blob
        assert not set(capabilities) & blob.keys()
        assert details.call_count == 1

        _reset_restrictions(user)
        monkeypatch.setattr(
            user_restrictions_module.cache,
            "get_details_by_hash",
            lambda *_args, **_kwargs: pytest.fail("session blob should hydrate"),
        )

        assert user.properties.restrictions.task == ["page001", "session-page"]
        assert user.properties.restrictions.belongs_to is Restriction.BELONGS_TO_NONE
        assert user.properties.restrictions.can_initiate_messages is True
        assert owner_projection_calls == [True]

        previous_fingerprint = session["restrictions"]["fingerprint"]
        user.permissions = {**user.permissions, "cat002": "VIEW"}
        _reset_restrictions(user)

        with MockRestrictions().patch_cache():
            assert user.properties.restrictions.value == [
                "cat002",
                "page001",
                "session-page",
            ]
        assert session["restrictions"]["fingerprint"] != previous_fingerprint


@pytest.mark.unit
def test_restrictions_builds_group_membership_from_stored_requires(monkeypatch):
    user = TestEntities.get(
        "USER",
        {
            "name": "Root Loaded Group User",
            "hash": "root-group-user",
            "requires": ["users", "group-one", "group-two"],
            "permissions": {"page-one": "VIEW"},
        },
    )
    monkeypatch.setattr(user_restrictions_module, "current_user", user)

    groups = user.properties.groups
    monkeypatch.setattr(
        type(groups),
        "value",
        property(lambda _self: pytest.fail("group relation must not be read")),
    )

    with _app().test_request_context("/"), MockRestrictions().patch_cache():
        restrictions = user.properties.restrictions
        assert restrictions.belongs_to == ["group-one", "group-two"]
        assert session["restrictions"]["belongs_to"] == ["group-one", "group-two"]
        assert restrictions.user_message_restrictions == ["group-one", "group-two"]


@pytest.mark.unit
def test_restrictions_empty_list_is_loaded_state():
    user = TestEntities.get(
        "USER",
        {
            "name": "No Access User",
            "hash": "no-access",
            "page": {"name": "No Access Page", "hash": "no-access-page"},
            "permissions": {},
        },
    )

    with MockRestrictions().patch_cache() as details:
        restrictions = user.properties.restrictions
        assert restrictions.value == []
        with pytest.raises(AttributeError):
            restrictions.value = ["users"]
        assert restrictions.task == []
        assert restrictions.form == []
        assert restrictions.users == []
        assert restrictions.belongs_to is Restriction.BELONGS_TO_NONE
        assert restrictions.user_message_restrictions == []
        assert restrictions.can_initiate_messages is False

    assert restrictions.is_set
    assert restrictions.value == []
    assert details.call_count == 0


@pytest.mark.unit
def test_session_membership_refreshes_without_permission_map_change(monkeypatch):
    user = TestEntities.get("USER", {"hash": "sessionmembership", "permissions": {"models": "VIEW"}})
    monkeypatch.setattr(user_restrictions_module, "current_user", user)
    user.requires = ["users", "groupa"]
    permissions = user.permissions_fingerprint
    with _app().test_request_context("/"), MockRestrictions().patch_cache():
        assert user.properties.restrictions.belongs_to == ["groupa"]
        previous = session["restrictions"]["fingerprint"]
        user.requires = ["users", "groupb"]
        _reset_restrictions(user)
        assert user.properties.restrictions.belongs_to == ["groupb"]
        assert session["restrictions"]["fingerprint"] != previous
        assert user.permissions_fingerprint == permissions


@pytest.mark.unit
def test_restrictions_clear_removes_session_blob():
    user = TestEntities.get(
        "USER",
        {
            "name": "Clear Session User",
            "hash": "clear-user",
            "page": {"name": "Clear Page", "hash": "clear-page"},
            "permissions": {},
        },
    )

    with _app().test_request_context("/"):
        session["restrictions"] = {"version": 2}

        user.properties.restrictions.clear()

        assert "restrictions" not in session


@pytest.mark.unit
def test_task_restrictions_include_user_pages_and_uncached_own_page():
    # Real Redis ENTITY_HASHES stores user-owned pages with kind == "user".
    member = TestEntities.get(
        "USER",
        {
            "name": "Reassigned Member",
            "hash": "reassigned-member",
            "page": {"name": "Marcus Reed", "hash": "marcus-page"},
            "permissions": {"marcus-page": "EDIT"},
        },
    )
    with MockRestrictions(
        kind_overrides={
            "marcus-page": {
                "hash": "marcus-page",
                "kind": "user",
                "requires": ["users"],
            }
        }
    ).patch_cache():
        assert member.properties.restrictions.task == ["marcus-page"]

    # Public users' pages return to_cache == {} and are omitted from ENTITY_HASHES.
    public_user = TestEntities.get(
        "USER",
        {
            "name": "Public Adopter",
            "hash": "public-adopter",
            "page": {"name": "Public Page", "hash": "public-page"},
            "permissions": {"public-page": "EDIT"},
        },
    )
    with MockRestrictions().patch_cache() as details:
        details.side_effect = lambda _hashes: {}
        assert public_user.properties.restrictions.task == ["public-page"]

    # Users who inherit access to their own page via Users: View still see My Page tasks.
    users_viewer = TestEntities.get(
        "USER",
        {
            "name": "Users Viewer",
            "hash": "users-viewer",
            "page": {
                "name": "Viewer Page",
                "hash": "viewer-page",
                "requires": ["users", "viewer-page"],
            },
            "permissions": {"users": "VIEW"},
        },
    )
    with MockRestrictions().patch_cache():
        assert users_viewer.properties.restrictions.task == ["viewer-page"]
