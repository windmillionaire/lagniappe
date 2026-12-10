"""Example data used in AI prompt few-shot examples."""

CATEGORY_EXAMPLE = {
    "category_name": "Books",
    "category_description": "A collection of individual book records.",
    "form_name": "Book Details",
    "form_schema": [
        {
            "id": "input-author",
            "input": "text",
            "title": "Author",
            "type": "input",
        },
        {
            "id": "input-publication-year",
            "input": "number",
            "title": "Publication Year",
            "type": "input",
        },
    ],
}

CATEGORY_CONTEXT_EXAMPLE = {
    "category_name": "Learning",
    "category_description": (
        "A shared context for different academic and activity subjects."
    ),
}

WOODWORKING_PROJECT_EXAMPLE = {
    "project_name": "Custom Woodworking Project",
    "project_description": "End-to-end process for planning, designing, and building custom woodworking pieces from initial concept through finishing",
    "model_tasks": [
        {
            "name": "Design & Planning",
            "form_schema": [
                {
                    "id": "input-a1b2c3d4",
                    "type": "input",
                    "input": "text",
                    "title": "Project Name",
                    "required": True,
                },
                {
                    "id": "select-e5f6g7h8",
                    "type": "select",
                    "title": "Project Type",
                    "options": [
                        {"label": "Furniture", "value": "f1u2r3n4"},
                        {"label": "Cabinetry", "value": "c5a6b7i8"},
                        {"label": "Decorative", "value": "d9e0c1o2"},
                        {"label": "Storage", "value": "s3t4o5r6"},
                    ],
                    "required": True,
                },
                {
                    "id": "textarea-i9j0k1l2",
                    "type": "textarea",
                    "title": "Design Notes",
                    "placeholder": "Describe the overall design concept, style, and key features",
                },
                {
                    "id": "input-m3n4o5p6",
                    "type": "input",
                    "input": "text",
                    "title": "Dimensions (L x W x H)",
                    "placeholder": 'e.g., 24" x 12" x 36"',
                    "required": True,
                },
                {
                    "id": "select-q7r8s9t0",
                    "type": "select",
                    "title": "Skill Level Required",
                    "options": [
                        {"label": "Beginner", "value": "b1e2g3i4"},
                        {"label": "Intermediate", "value": "i5n6t7e8"},
                        {"label": "Advanced", "value": "a9d0v1a2"},
                    ],
                },
            ],
        },
        {
            "name": "Material Planning",
            "form_schema": [
                {
                    "id": "table-u1v2w3x4",
                    "type": "table",
                    "title": "Wood Materials",
                    "columns": [
                        {
                            "id": "row-y5z6a7b8",
                            "type": "input",
                            "input": "text",
                            "title": "Wood Type",
                        },
                        {
                            "id": "row-c9d0e1f2",
                            "type": "input",
                            "input": "text",
                            "title": "Dimensions Needed",
                        },
                        {
                            "id": "row-g3h4i5j6",
                            "type": "input",
                            "input": "number",
                            "title": "Board Feet",
                        },
                    ],
                },
                {
                    "id": "table-k7l8m9n0",
                    "type": "table",
                    "title": "Hardware & Supplies",
                    "columns": [
                        {
                            "id": "row-o1p2q3r4",
                            "type": "input",
                            "input": "text",
                            "title": "Item",
                        },
                        {
                            "id": "row-s5t6u7v8",
                            "type": "input",
                            "input": "number",
                            "title": "Quantity",
                        },
                        {"id": "row-w9x0y1z2", "type": "checkbox", "title": "In Stock"},
                    ],
                },
                {
                    "id": "input-a3b4c5d6",
                    "type": "input",
                    "input": "number",
                    "title": "Estimated Total Cost",
                    "placeholder": "Materials cost estimate",
                },
            ],
        },
        {
            "name": "Construction",
            "form_schema": [
                {
                    "id": "table-e7f8g9h0",
                    "type": "table",
                    "title": "Construction Steps",
                    "columns": [
                        {
                            "id": "row-i1j2k3l4",
                            "type": "input",
                            "input": "text",
                            "title": "Step Description",
                        },
                        {
                            "id": "row-m5n6o7p8",
                            "type": "input",
                            "input": "date",
                            "title": "Date Completed",
                        },
                        {"id": "row-q9r0s1t2", "type": "checkbox", "title": "Complete"},
                    ],
                },
                {
                    "id": "textarea-u3v4w5x6",
                    "type": "textarea",
                    "title": "Build Notes",
                    "placeholder": "Document any challenges, modifications, or lessons learned",
                },
            ],
        },
        {
            "name": "Finishing",
            "form_schema": [
                {
                    "id": "select-y7z8a9b0",
                    "type": "select",
                    "title": "Finish Type",
                    "options": [
                        {"label": "Polyurethane", "value": "p1o2l3y4"},
                        {"label": "Danish Oil", "value": "d5a6n7i8"},
                        {"label": "Shellac", "value": "s9h0e1l2"},
                        {"label": "Lacquer", "value": "l3a4c5q6"},
                        {"label": "Wax", "value": "w7a8x9f0"},
                    ],
                    "required": True,
                },
                {
                    "id": "input-c1d2e3f4",
                    "type": "input",
                    "input": "number",
                    "title": "Number of Coats Applied",
                },
                {
                    "id": "textarea-g5h6i7j8",
                    "type": "textarea",
                    "title": "Finishing Notes",
                    "placeholder": "Sanding grits used, drying times, final results",
                },
            ],
        },
    ],
}

ROOM_CLEANING_PROJECT_EXAMPLE = {
    "project_name": "Room Cleaning Process",
    "project_description": "Systematic approach to cleaning different rooms with consistent task organization and optional progress tracking",
    "model_tasks": [
        {"name": "Dusting & Surfaces", "form_schema": []},
        {"name": "Floor Cleaning", "form_schema": []},
        {
            "name": "Final Check",
            "form_schema": [
                {
                    "id": "checkbox-c9l0e1a2",
                    "type": "checkbox",
                    "title": "All Items Returned to Place",
                },
                {
                    "id": "checkbox-t3r4a5s6",
                    "type": "checkbox",
                    "title": "Trash Emptied",
                },
                {
                    "id": "input-t7i8m9e0",
                    "type": "input",
                    "input": "number",
                    "title": "Total Time (minutes)",
                },
            ],
        },
    ],
}

MONTHLY_SCHEDULING_EXAMPLES = [
    {
        "request": "first Monday",
        "example": {
            "type": "ordinal_weekday",
            "ordinal": 1,
            "weekday": 0,
            "day": None,
            "text": "first Monday of the month",
        },
    },
    {
        "request": "15th",
        "example": {
            "type": "specific_day",
            "day": 15,
            "ordinal": None,
            "weekday": None,
            "text": "15th of the month",
        },
    },
    {
        "request": "last day of the month",
        "example": {
            "type": "last_day",
            "day": None,
            "ordinal": None,
            "weekday": None,
            "text": "last day of the month",
        },
    },
    {
        "request": "third Friday",
        "example": {
            "type": "ordinal_weekday",
            "ordinal": 3,
            "weekday": 4,
            "day": None,
            "text": "third Friday of the month",
        },
    },
    {
        "request": "last Tuesday",
        "example": {
            "type": "ordinal_weekday",
            "ordinal": -1,
            "weekday": 1,
            "day": None,
            "text": "last Tuesday of the month",
        },
    },
]

YEARLY_SCHEDULING_EXAMPLES = [
    {
        "request": "December 25th",
        "example": {
            "month": 12,
            "type": "specific_day",
            "day": 25,
            "ordinal": None,
            "weekday": None,
            "text": "annually on December 25th",
        },
    },
    {
        "request": "third Thursday in November",
        "example": {
            "month": 11,
            "type": "ordinal_weekday",
            "ordinal": 3,
            "weekday": 3,
            "day": None,
            "text": "annually on the third Thursday in November",
        },
    },
    {
        "request": "last day of June",
        "example": {
            "month": 6,
            "type": "last_day",
            "day": None,
            "ordinal": None,
            "weekday": None,
            "text": "annually on the last day of June",
        },
    },
    {
        "request": "first Monday in September",
        "example": {
            "month": 9,
            "type": "ordinal_weekday",
            "ordinal": 1,
            "weekday": 0,
            "day": None,
            "text": "annually on the first Monday in September",
        },
    },
    {
        "request": "last Friday in December",
        "example": {
            "month": 12,
            "type": "ordinal_weekday",
            "ordinal": -1,
            "weekday": 4,
            "day": None,
            "text": "annually on the last Friday in December",
        },
    },
]

PERIODIC_SCHEDULING_EXAMPLES = [
    {
        "request": "every 3 days",
        "example": {"unit": "day", "interval": 3, "text": "every 3 days"},
    },
    {
        "request": "every 2 weeks",
        "example": {"unit": "week", "interval": 2, "text": "every 2 weeks"},
    },
    {
        "request": "monthly",
        "example": {"unit": "month", "interval": 1, "text": "every month"},
    },
    {
        "request": "every other week",
        "example": {"unit": "week", "interval": 2, "text": "every other week"},
    },
    {
        "request": "every 6 months",
        "example": {"unit": "month", "interval": 6, "text": "every 6 months"},
    },
    {
        "request": "annually",
        "example": {"unit": "year", "interval": 1, "text": "every year"},
    },
]
