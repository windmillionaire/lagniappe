"""User selection and dependency-aware skip projection for proposals."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


from lagniappe.core import exceptions

from .references import _referenced_action_ids


def toggle_proposal_action_skip(proposal: object, index: int) -> dict[str, list[int]]:
    """Toggle skipped state for an action and its dependent actions."""
    return toggle_proposal_action_indexes(
        proposal,
        index,
        [index],
        include_dependencies=True,
    )


def toggle_proposal_action_indexes(
    proposal: object,
    index: int,
    indexes: Iterable[int] | None,
    include_dependencies: bool = True,
) -> dict[str, list[int]]:
    """Toggle skipped state for a display group of proposal actions."""
    if not isinstance(proposal, dict):
        raise exceptions.AIException("Report proposal must be a JSON object.")
    actions = proposal.get("actions")
    if not isinstance(actions, list) or any(
        not isinstance(action, dict) for action in actions
    ):
        raise exceptions.AIException("Report proposal must include actions.")
    if index < 0 or index >= len(actions):
        raise exceptions.ValidationError("Action not found.")

    changed_indexes = set()
    for action_index in indexes or []:
        if action_index < 0 or action_index >= len(actions):
            raise exceptions.ValidationError("Action not found.")
        if include_dependencies:
            changed_indexes.update(_dependent_action_indexes(actions, action_index))
        else:
            changed_indexes.add(action_index)

    if include_dependencies:
        changed_indexes.update(_dependent_action_indexes(actions, index))
    else:
        changed_indexes.add(index)
    return _set_proposal_action_skip(actions, index, changed_indexes)


def _set_proposal_action_skip(actions, index, changed_indexes):
    skip = actions[index].get("skip") is not True
    for action_index in changed_indexes:
        if skip:
            actions[action_index]["skip"] = True
        else:
            actions[action_index].pop("skip", None)

    return {
        "changed": sorted(action_index + 1 for action_index in changed_indexes),
        "skipped": [
            action_index + 1
            for action_index, action in enumerate(actions)
            if action.get("skip") is True
        ],
    }


def _dependent_action_indexes(actions, index):
    skipped_ids = set()
    skipped_indexes = {index}
    action = actions[index]
    if action.get("id"):
        skipped_ids.add(action["id"])

    changed = True
    while changed:
        changed = False
        for action_index, action in enumerate(actions):
            if action_index in skipped_indexes:
                continue
            dependencies = set(_referenced_action_ids(action))
            if dependencies.intersection(skipped_ids):
                skipped_indexes.add(action_index)
                if action.get("id"):
                    skipped_ids.add(action["id"])
                changed = True

    return skipped_indexes
