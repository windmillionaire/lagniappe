from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import UserCreationData
    from flask import Request
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from flask import abort, request
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.entities import Entities, index
from lagniappe.core.definitions import Action, Resource
from lagniappe.core.tools.auth.references import SubmittedReferenceResolver
from lagniappe.core.tools.services import identity_platform
from lagniappe.web.auth import authenticated_user, permission
from lagniappe.web.pagination import pagination_options
from lagniappe.web import responses

from . import users


@users.route("/index", methods=["GET"])
@permission(Resource.USERS, Action.RESTRICTED)
def user_index() -> ResponseReturnValue:
    user_index = index.UserIndex()

    return responses.index("users", user_index)


@users.route("/rows", methods=["GET"])
@permission(Resource.USERS, Action.VIEW)
def rows() -> ResponseReturnValue:
    user_index = index.UserIndex(mode=request.args.get("mode"), **pagination_options())
    users = user_index.users

    return responses.rows(users, user_index)


def user_data(request: Request) -> UserCreationData:
    if "ai_access" in request.form and not current_user.is_admin:
        abort(403)

    actor = authenticated_user()
    group_keys = [group_key for group_key in request.form.getlist("group") if group_key]
    if group_keys and not actor.is_admin:
        abort(403)

    selected_page = request.form.get("page")
    resolver = SubmittedReferenceResolver(actor, selected_page, *group_keys)
    page = resolver.one(
        selected_page,
        expected=Entities.PAGE,
        action=Action.EDIT,
        predicate=lambda candidate: (
            candidate.db.get("user") is None
            and (actor.is_admin or not candidate.restricted_to)
        ),
    )
    groups = resolver.many(
        group_keys,
        expected=Entities.USER_GROUP,
        action=Action.VIEW,
        predicate=lambda group: group.entity_kind == "group",
    )
    data: UserCreationData = {
        "name": request.form.get("name"),
        "email": request.form.get("email"),
        "page": page,
        "groups": groups,
    }
    if "ai_access" in request.form:
        data["ai_access"] = request.form.get("ai_access")
    return data


def _delete_identity_login_account(user):
    if not user or CONFIG.testing or getattr(user, "is_test_user", False):
        return

    email = str(getattr(user, "email", "") or "").strip().lower()
    if not email:
        return

    identity_platform.delete_account_by_email(email)


@users.route("/create", methods=["POST"])
@permission(Resource.USERS, Action.CREATE)
def create() -> ResponseReturnValue:
    requested_email = str(request.form.get("email") or "").strip().casefold()
    owner_email = str(CONFIG.ADMIN_EMAIL or "").strip().casefold()
    if requested_email and requested_email == owner_email:
        return responses.error(
            "The site owner's email address cannot be used to create a new user."
        )
    try:
        new_user = Entities.USER.create(
            user_data(request),
            adopt_public=current_user.is_admin,
        )
    except (exceptions.ValidationError, TypeError, ValueError) as error:
        return responses.error(str(error))

    new_user.save()

    return responses.rows(new_user, index.UserIndex())


@users.route("<key>/delete", methods=["DELETE"])
@permission(Resource.USERS, Action.DELETE, expected=(Entities.USER, Entities.PAGE))
def delete(
    key: str, **kwargs: Unpack[EntityContext[models.User | models.Page]]
) -> ResponseReturnValue:
    entity = kwargs["entity"]
    if not entity:
        return responses.not_found("User not found")

    page = entity.page if isinstance(entity, Entities.USER) else entity
    if not isinstance(page, Entities.PAGE):
        return responses.not_found("User not found")

    user = entity if isinstance(entity, Entities.USER) else page.user
    if user and user.is_owner:
        abort(403)
    if user and user.is_admin and not current_user.is_owner:
        abort(403)
    try:
        _delete_identity_login_account(user)
    except Exception as e:
        return responses.error(
            "Could not delete the user's login account. Please try again.",
            exception=e,
        )

    options = request.get_json(silent=True) or {}
    if options.get("delete-page", True) is False:
        if user is None:
            return responses.not_found("User not found")
        Entities.delete(user, preserve_user_pages=True)
    else:
        Entities.delete(page)

    return responses.ok()
