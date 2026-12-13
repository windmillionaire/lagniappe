"""Fresh-install starter workspace templates, Owner AI setup helper, and Home welcome state."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict, cast

from google.cloud.datastore import Entity as DatastoreEntity

from lagniappe import CONFIG
from lagniappe.core.definitions import AI, Fetch, MutationIntent
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.database.core import DATA
from lagniappe.core.tools.database.get import datastore_key, urlsafe_key
from lagniappe.core.tools.database.transactions import retry_aborted

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User


STARTER_MARKER_ID = "starter-templates"
STARTER_MARKER_VERSION = 1

STARTER_AUTOMATION_NAME = "What would you like to keep track of?"
STARTER_AUTOMATION_PLACEHOLDER = (
    "e.g., recipes, rental properties, gardening, client projects..."
)
STARTER_AUTOMATION_PROMPT = """\
Help me set up a clean, practical way to track whatever I described in my note.

First, check what Categories, Projects, and Forms already exist in my workspace so we reuse or extend anything that already fits instead of creating duplicates.

Then propose a right-sized structure for this topic:
- Use a Category when I will keep separate Pages for individual things (only attach a default Page Form if every item shares the same small set of fields).
- Use a Project with 3 to 6 Model Tasks when I am tracking ongoing or repeatable work (only attach Task Forms where consistent fields add real value).
- Pair a Category and a Project when I need to track both durable items and repeatable work performed on them.
- Keep forms lean and avoid duplicating built-in fields like Name, Description, Category, Page, Project, Assignee, or Due Date.
- Only create actual Pages or Tasks for specific items I explicitly named; otherwise leave the new structure clean and ready for me to fill in.

In the plan summary, briefly explain how the pieces fit together and suggest a good first Page or Task to add once approved."""


class StarterFormSpec(TypedDict):
    name: str
    schema: list[dict[str, object]]


class StarterCategorySpec(TypedDict):
    slug: str
    name: str
    description: str
    blurb: str
    form: StarterFormSpec


class StarterModelTaskSpec(TypedDict):
    name: str
    form: NotRequired[StarterFormSpec]


class StarterProjectSpec(TypedDict):
    slug: str
    name: str
    description: str
    blurb: str
    model_tasks: list[StarterModelTaskSpec]


class StarterLinkView(TypedDict):
    slug: str
    name: str
    kind: Literal["category", "project"]
    url: str
    blurb: str


class StarterPlanSuggestion(TypedDict):
    label: str
    prompt: str


class StarterWelcomeContext(TypedDict):
    links: list[StarterLinkView]
    ai_enabled: bool
    plan_suggestions: list[StarterPlanSuggestion]
    automation_key: str | None
    automation_name: str | None


STARTER_CATEGORIES: tuple[StarterCategorySpec, ...] = (
    {
        "slug": "movies",
        "name": "Movies",
        "description": "Track movies and shows to watch, currently watching, or already seen.",
        "blurb": "Category with a default Page form for a personal watchlist.",
        "form": {
            "name": "Movie Details",
            "schema": [
                {
                    "id": "select-movie-status",
                    "type": "select",
                    "title": "Status",
                    "options": [
                        {"label": "Want to Watch", "value": "want-to-watch"},
                        {"label": "Watching", "value": "watching"},
                        {"label": "Watched", "value": "watched"},
                        {"label": "Rewatch", "value": "rewatch"},
                    ],
                },
                {
                    "id": "select-movie-format",
                    "type": "select",
                    "title": "Format",
                    "options": [
                        {"label": "Movie", "value": "movie"},
                        {"label": "Series", "value": "series"},
                        {"label": "Documentary", "value": "documentary"},
                        {"label": "Mini-Series", "value": "mini-series"},
                    ],
                },
                {
                    "id": "input-movie-genre",
                    "type": "input",
                    "input": "text",
                    "title": "Genre",
                    "placeholder": "e.g., Sci-Fi, Comedy, Drama",
                },
                {
                    "id": "select-movie-rating",
                    "type": "select",
                    "title": "Rating",
                    "options": [
                        {"label": "1 - Skip", "value": "1"},
                        {"label": "2 - Okay", "value": "2"},
                        {"label": "3 - Good", "value": "3"},
                        {"label": "4 - Great", "value": "4"},
                        {"label": "5 - Favorite", "value": "5"},
                    ],
                },
                {
                    "id": "input-movie-where",
                    "type": "input",
                    "input": "text",
                    "title": "Where to Watch",
                    "placeholder": "e.g., Netflix, Criterion, Theater",
                },
                {
                    "id": "input-movie-rec",
                    "type": "input",
                    "input": "text",
                    "title": "Recommended By",
                    "placeholder": "Person, podcast, or review",
                },
            ],
        },
    },
    {
        "slug": "vehicles",
        "name": "Vehicles",
        "description": "Keep a page for each vehicle with its details, documents, and service tasks.",
        "blurb": "Category for your cars or bikes, paired with Vehicle Maintenance.",
        "form": {
            "name": "Vehicle Details",
            "schema": [
                {
                    "id": "input-vehicle-year",
                    "type": "input",
                    "input": "number",
                    "title": "Year",
                    "placeholder": "e.g., 2021",
                },
                {
                    "id": "input-vehicle-make",
                    "type": "input",
                    "input": "text",
                    "title": "Make",
                    "placeholder": "e.g., Honda",
                },
                {
                    "id": "input-vehicle-model",
                    "type": "input",
                    "input": "text",
                    "title": "Model",
                    "placeholder": "e.g., Civic",
                },
                {
                    "id": "input-vehicle-plate",
                    "type": "input",
                    "input": "text",
                    "title": "License Plate",
                },
                {
                    "id": "input-vehicle-vin",
                    "type": "input",
                    "input": "text",
                    "title": "VIN",
                },
            ],
        },
    },
)


STARTER_PROJECTS: tuple[StarterProjectSpec, ...] = (
    {
        "slug": "vehicle-maintenance",
        "name": "Vehicle Maintenance",
        "description": "Track oil changes, repairs, renewals, and routine upkeep for your vehicles.",
        "blurb": "Project with model tasks and service forms to attach to Vehicles.",
        "model_tasks": [
            {
                "name": "Oil Change",
                "form": {
                    "name": "Oil Change Record",
                    "schema": [
                        {
                            "id": "input-oil-mileage",
                            "type": "input",
                            "input": "number",
                            "title": "Mileage",
                        },
                        {
                            "id": "input-oil-type",
                            "type": "input",
                            "input": "text",
                            "title": "Oil Type / Weight",
                            "placeholder": "e.g., 0W-20 Synthetic",
                        },
                        {
                            "id": "select-oil-service",
                            "type": "select",
                            "title": "Performed By",
                            "options": [
                                {"label": "Shop", "value": "shop"},
                                {"label": "DIY", "value": "diy"},
                            ],
                        },
                        {
                            "id": "input-oil-shop",
                            "type": "input",
                            "input": "text",
                            "title": "Shop Name",
                        },
                        {
                            "id": "input-oil-cost",
                            "type": "input",
                            "input": "number",
                            "title": "Cost",
                        },
                        {
                            "id": "input-oil-next",
                            "type": "input",
                            "input": "number",
                            "title": "Next Due Mileage",
                        },
                    ],
                },
            },
            {
                "name": "Repair",
                "form": {
                    "name": "Repair Record",
                    "schema": [
                        {
                            "id": "input-repair-mileage",
                            "type": "input",
                            "input": "number",
                            "title": "Mileage",
                        },
                        {
                            "id": "textarea-repair-issue",
                            "type": "textarea",
                            "title": "Issue / Symptom",
                        },
                        {
                            "id": "textarea-repair-work",
                            "type": "textarea",
                            "title": "Work Done & Parts",
                        },
                        {
                            "id": "input-repair-shop",
                            "type": "input",
                            "input": "text",
                            "title": "Shop Name",
                        },
                        {
                            "id": "input-repair-cost",
                            "type": "input",
                            "input": "number",
                            "title": "Cost",
                        },
                        {
                            "id": "input-repair-warranty",
                            "type": "input",
                            "input": "text",
                            "title": "Warranty Info",
                            "placeholder": "e.g., 12 mo / 12,000 mi",
                        },
                    ],
                },
            },
            {
                "name": "Registration & Inspection",
                "form": {
                    "name": "Registration & Inspection Record",
                    "schema": [
                        {
                            "id": "input-reg-expires",
                            "type": "input",
                            "input": "date",
                            "title": "Expiration Date",
                        },
                        {
                            "id": "input-reg-fee",
                            "type": "input",
                            "input": "number",
                            "title": "Fee",
                        },
                        {
                            "id": "input-reg-confirm",
                            "type": "input",
                            "input": "text",
                            "title": "Confirmation / Sticker #",
                        },
                        {
                            "id": "select-reg-inspection",
                            "type": "select",
                            "title": "Inspection Result",
                            "options": [
                                {"label": "Passed", "value": "passed"},
                                {"label": "Needs Follow-Up", "value": "follow-up"},
                                {"label": "Not Required", "value": "not-required"},
                            ],
                        },
                    ],
                },
            },
            {
                "name": "Tires & Routine Service",
                "form": {
                    "name": "Routine Service Record",
                    "schema": [
                        {
                            "id": "input-service-mileage",
                            "type": "input",
                            "input": "number",
                            "title": "Mileage",
                        },
                        {
                            "id": "input-service-type",
                            "type": "input",
                            "input": "text",
                            "title": "Service Performed",
                            "placeholder": "e.g., Tire rotation, brake pads, air filter",
                        },
                        {
                            "id": "input-service-shop",
                            "type": "input",
                            "input": "text",
                            "title": "Shop / DIY",
                        },
                        {
                            "id": "input-service-cost",
                            "type": "input",
                            "input": "number",
                            "title": "Cost",
                        },
                    ],
                },
            },
        ],
    },
    {
        "slug": "housecleaning",
        "name": "Housecleaning",
        "description": "Keep recurring household cleaning and seasonal upkeep on track without heavy forms.",
        "blurb": "Lightweight Project with checklists and form-free chores.",
        "model_tasks": [
            {
                "name": "Weekly Reset",
                "form": {
                    "name": "Weekly Reset Checklist",
                    "schema": [
                        {
                            "id": "todo-weekly-checklist",
                            "type": "todo",
                            "title": "Checklist",
                        },
                    ],
                },
            },
            {"name": "Kitchen"},
            {"name": "Bathrooms"},
            {
                "name": "Deep Cleaning",
                "form": {
                    "name": "Deep Cleaning Notes",
                    "schema": [
                        {
                            "id": "todo-deep-checklist",
                            "type": "todo",
                            "title": "Checklist",
                        },
                        {
                            "id": "textarea-deep-supplies",
                            "type": "textarea",
                            "title": "Supplies Needed",
                        },
                    ],
                },
            },
        ],
    },
)


_PLAN_SUGGESTIONS_BY_SLUG: tuple[tuple[str, StarterPlanSuggestion], ...] = (
    (
        "vehicles",
        {
            "label": "Add my car to Vehicles",
            "prompt": (
                "Add my car to Vehicles and set up recurring Vehicle Maintenance "
                "tasks for oil changes and registration: "
            ),
        },
    ),
    (
        "movies",
        {
            "label": "Add a favorite movie",
            "prompt": "Add my favorite movie to Movies with its details filled in: ",
        },
    ),
    (
        "housecleaning",
        {
            "label": "Set up housecleaning for my home",
            "prompt": (
                "Create a page for my home and set up recurring Housecleaning "
                "tasks for the rooms I want to keep up with."
            ),
        },
    ),
)


def _marker_key():
    return site_database.key(STARTER_MARKER_ID)


def _run_transaction(operation):
    client = DATA.datastore
    if hasattr(client, "transaction"):
        with client.transaction():
            return operation()
    return operation()


@retry_aborted
def _claim_fresh_seed() -> bool:
    """Atomically claim the one-time starter-template seed marker."""
    marker_key = _marker_key()

    def claim() -> bool:
        existing = DATA.datastore.get(marker_key)
        if existing is not None:
            return False
        marker = DatastoreEntity(
            marker_key,
            exclude_from_indexes=("entities", "automation_key"),
        )
        marker.update(
            {
                "version": STARTER_MARKER_VERSION,
                "status": "seeding",
                "owner_seeded": False,
                "welcome_dismissed": False,
                "started_at": datetime.now(UTC),
            }
        )
        DATA.datastore.put(marker)
        return True

    return bool(_run_transaction(claim))


@retry_aborted
def _claim_owner_seed() -> bool:
    """Atomically claim the one-time Owner first-login starter setup."""
    marker_key = _marker_key()

    def claim() -> bool:
        marker = DATA.datastore.get(marker_key)
        if marker is None or marker.get("status") != "seeded":
            return False
        if marker.get("owner_seeded"):
            return False
        marker["owner_seeded"] = True
        marker["owner_seeded_at"] = datetime.now(UTC)
        DATA.datastore.put(marker)
        return True

    return bool(_run_transaction(claim))


def _persist_seeded_marker(entities_meta: list[dict[str, str]]) -> None:
    marker_key = _marker_key()
    marker = DATA.datastore.get(marker_key) or DatastoreEntity(
        marker_key,
        exclude_from_indexes=("entities", "automation_key"),
    )
    marker.exclude_from_indexes = set(marker.exclude_from_indexes) | {
        "entities",
        "automation_key",
    }
    marker.update(
        {
            "version": STARTER_MARKER_VERSION,
            "status": "seeded",
            "owner_seeded": bool(marker.get("owner_seeded", False)),
            "welcome_dismissed": bool(marker.get("welcome_dismissed", False)),
            "entities": entities_meta,
            "seeded_at": datetime.now(UTC),
        }
    )
    DATA.datastore.put(marker)


def _create_starter_category(spec: StarterCategorySpec) -> dict[str, str]:
    form_spec = spec["form"]
    form = Entities.FORM.create(
        {
            "name": form_spec["name"],
            "form-type": "page",
            "schema": form_spec["schema"],
        }
    )
    category = Entities.CATEGORY.create(
        {
            "name": spec["name"],
            "description": spec["description"],
            "form": form,
        }
    )
    category.add_mutation_intents(
        MutationIntent.standard(form, reason="starter-category-form")
    )
    Entities.save(category)
    return {
        "slug": spec["slug"],
        "kind": "category",
        "key": category.urlsafe_key,
        "blurb": spec["blurb"],
    }


def _create_starter_project(spec: StarterProjectSpec) -> dict[str, str]:
    project = Entities.PROJECT.create(
        {
            "name": spec["name"],
            "description": spec["description"],
        }
    )
    for order, model_spec in enumerate(spec["model_tasks"]):
        model_task = Entities.MODEL_TASK.create(
            project,
            {"name": model_spec["name"]},
        )
        model_task.order = order
        project.add_mutation_intents(
            MutationIntent.standard(
                model_task,
                reason="starter-project-model-task",
            )
        )
        if form_spec := model_spec.get("form"):
            form = Entities.FORM.create(
                {
                    "name": form_spec["name"],
                    "form-type": "task",
                    "schema": form_spec["schema"],
                }
            )
            model_task.form = form
            project.add_mutation_intents(
                MutationIntent.standard(
                    form,
                    reason="starter-project-model-task-form",
                )
            )
    Entities.save(project)
    return {
        "slug": spec["slug"],
        "kind": "project",
        "key": project.urlsafe_key,
        "blurb": spec["blurb"],
    }


def seed_fresh_install_starters(*, force: bool = False) -> bool:
    """Seed empty starter Categories, Projects, Model Tasks, and Forms once on fresh install."""
    if not force and getattr(CONFIG, "testing", False):
        return False
    if not _claim_fresh_seed():
        return False

    entities_meta: list[dict[str, str]] = []
    try:
        for category_spec in STARTER_CATEGORIES:
            entities_meta.append(_create_starter_category(category_spec))
        for project_spec in STARTER_PROJECTS:
            entities_meta.append(_create_starter_project(project_spec))
    except Exception:
        DATA.datastore.delete(_marker_key())
        raise

    _persist_seeded_marker(entities_meta)
    site_database.bump_fingerprint("home")
    return True


def ensure_owner_starter_setup(user: User | None, *, force: bool = False) -> bool:
    """Create the Owner's starter AI Automation once on first login after a fresh install."""
    if user is None or not getattr(user, "is_owner", False):
        return False
    if not force and getattr(CONFIG, "testing", False):
        return False

    marker = site_database.starter_templates()
    if marker is None or marker.get("status") != "seeded" or marker.get("owner_seeded"):
        return False
    if not _claim_owner_seed():
        return False

    if not getattr(CONFIG, "AI_ENABLED", False) or not user.access(AI.CREATE):
        return False

    automation = Entities.AUTOMATION.create(
        user=user,
        name=STARTER_AUTOMATION_NAME,
        prompt=STARTER_AUTOMATION_PROMPT,
        trigger="manual",
        schedule={},
        inputs={
            "types": ["text"],
            "text_placeholder": STARTER_AUTOMATION_PLACEHOLDER,
            "keep_voice_file": False,
        },
        execution_mode="review",
        delivery={"notify": True, "email_self": False, "skip_if_empty": False},
        enabled=True,
    )
    Entities.save(automation)
    Entities.touch(user)

    marker_key = _marker_key()
    updated = DATA.datastore.get(marker_key)
    if updated is not None:
        updated.exclude_from_indexes = set(updated.exclude_from_indexes) | {
            "entities",
            "automation_key",
        }
        updated["automation_key"] = automation.urlsafe_key
        DATA.datastore.put(updated)
    site_database.bump_fingerprint("home")
    return True


def _resolve_live_starter_links(
    marker: Mapping[str, object],
) -> list[StarterLinkView]:
    raw_entries = marker.get("entities")
    if not isinstance(raw_entries, list):
        return []

    parsed: list[tuple[dict[str, str], object]] = []
    keys = []
    for item in raw_entries:
        if not isinstance(item, Mapping):
            continue
        raw_key = str(item.get("key") or "").strip()
        kind = str(item.get("kind") or "").strip()
        if not raw_key or kind not in {"category", "project"}:
            continue
        try:
            key = datastore_key(raw_key)
        except Exception:
            continue
        keys.append(key)
        parsed.append(
            (
                {
                    "slug": str(item.get("slug") or ""),
                    "kind": kind,
                    "blurb": str(item.get("blurb") or ""),
                },
                key,
            )
        )

    if not keys:
        return []

    loaded = Entities.fetch(*keys, request=Fetch.direct())
    by_key = {
        urlsafe_key(entity.key): entity
        for entity in loaded
        if getattr(entity, "key", None) is not None
    }

    links: list[StarterLinkView] = []
    for meta, key in parsed:
        entity = by_key.get(urlsafe_key(key))
        if entity is None:
            continue
        expected_cls = (
            Entities.CATEGORY if meta["kind"] == "category" else Entities.PROJECT
        )
        if not isinstance(entity, expected_cls):
            continue
        links.append(
            {
                "slug": meta["slug"],
                "name": str(entity.name or ""),
                "kind": cast(Literal["category", "project"], meta["kind"]),
                "url": entity.url,
                "blurb": meta["blurb"],
            }
        )
    return links


_UNSET = sentinel("_UNSET")


def starter_welcome_context(
    user: User | None,
    *,
    marker: DatastoreEntity | None | object = _UNSET,
) -> StarterWelcomeContext | None:
    """Return the Owner's undismissed Starter Workspace welcome context, or None."""
    if user is None or not getattr(user, "is_owner", False):
        return None
    resolved_marker = (
        site_database.starter_templates()
        if marker is _UNSET
        else cast("DatastoreEntity | None", marker)
    )
    if (
        resolved_marker is None
        or resolved_marker.get("status") != "seeded"
        or resolved_marker.get("welcome_dismissed")
    ):
        return None

    links = _resolve_live_starter_links(resolved_marker)
    ai_enabled = bool(
        getattr(CONFIG, "AI_ENABLED", False) and user.access(AI.CREATE)
    )

    automation_key: str | None = None
    automation_name: str | None = None
    if ai_enabled:
        raw_automation = str(resolved_marker.get("automation_key") or "").strip()
        if raw_automation:
            automation = Entities.fetch_one(raw_automation, request=Fetch.direct())
            if isinstance(automation, Entities.AUTOMATION):
                automation_key = automation.urlsafe_key
                automation_name = automation.name

    present_slugs = {item["slug"] for item in links}
    plan_suggestions: list[StarterPlanSuggestion] = []
    if ai_enabled:
        for slug, suggestion in _PLAN_SUGGESTIONS_BY_SLUG:
            if slug in present_slugs:
                plan_suggestions.append(suggestion)

    if not links and not automation_key:
        return None

    return {
        "links": links,
        "ai_enabled": ai_enabled,
        "plan_suggestions": plan_suggestions,
        "automation_key": automation_key,
        "automation_name": automation_name,
    }


@retry_aborted
def dismiss_starter_welcome(user: User | None) -> bool:
    """Permanently dismiss the Owner's Home Starter Workspace card."""
    if user is None or not getattr(user, "is_owner", False):
        return False

    marker_key = _marker_key()

    def dismiss() -> bool:
        marker = DATA.datastore.get(marker_key)
        if marker is None:
            return False
        marker["welcome_dismissed"] = True
        marker["welcome_dismissed_at"] = datetime.now(UTC)
        DATA.datastore.put(marker)
        return True

    dismissed = bool(_run_transaction(dismiss))
    if dismissed:
        site_database.bump_fingerprint("home")
    return dismissed
