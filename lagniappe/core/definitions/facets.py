"""Search facet definitions for filtering search results by entity type."""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class SearchFacet:
    """Metadata for a search result facet."""

    name: str
    icon: str
    kind: str
    title: str


class SearchFacets(Enum):
    """
    Enum of available search facets.

    Each facet defines metadata for a search result entity type including
    name, icon, kind, and display title.
    """

    CATEGORIES = SearchFacet("categories", "category", "category", "Categories")
    PAGES = SearchFacet("pages", "page", "page", "Pages")
    PROJECTS = SearchFacet("projects", "project", "project", "Projects")
    TASKS = SearchFacet("tasks", "task", "task", "Tasks")
    HELP = SearchFacet("help", "help", "help", "Help")
    FILES = SearchFacet("files", "file", "file", "Files")
    FORMS = SearchFacet("forms", "form", "form", "Forms")
    USERS = SearchFacet("users", "user", "user", "Users")
