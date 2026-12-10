"""Function declaration for on-site planner URL image staging."""

from google.genai import types

STAGE_IMAGE_FROM_URL = types.FunctionDeclaration(
    name="stage_image_from_url",
    description=(
        "Download, verify, and stage a direct public HTTPS raster image "
        "(JPEG, PNG, GIF, or WebP, at most 10 MiB) into this Plan for use in "
        "set_page_image (file_usage='page_image') or inline document_markdown "
        "(![alt](doc-image:hash:<12-character-hash>) with "
        "file_usage='document_image'). Pass a direct image file URL, not an "
        "HTML web page URL. Returns report_file_ref, dimensions, metadata, "
        "and a visual preview so you can verify the image before using it. "
        "Discarded images are not persisted and need not appear in file_usage."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": (
                    "Direct public HTTPS URL of a JPEG, PNG, GIF, or WebP "
                    "image (at most 10 MiB)."
                ),
            },
            "filename": {
                "type": "string",
                "description": (
                    "Optional descriptive filename label for the staged image "
                    "(e.g. 'The_Daughters_of_Edward_Darley_Boit.jpg')."
                ),
            },
        },
        "required": ["url"],
    }),
)
