"""Constants for debug context extraction."""

import sys

# Types to skip when extracting local variables
SKIP_TYPES = (type, type(lambda: None), type(sys))

# Keys in entity.db that are stored as JSON strings and should be decoded
JSON_DB_KEYS = {
    "options",
    "assets",
    "definitions",
    "schema",
    "permissions",
    "settings",
    "submission",
    "schedule",
}
