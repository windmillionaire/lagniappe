"""Pure OpenAPI document assembly from external contract definitions."""

from copy import deepcopy
from typing import Any

from . import definitions
from ..planner import file_usage_schema


def build_openapi_document(*, app_name: str, server_url: str) -> dict[str, object]:
    """Return the machine-readable workflow and contract for external agents."""
    plan_parameter = {
        "name": "plan_id",
        "in": "path",
        "required": True,
        "description": "The opaque plan ID returned by createPlan.",
        "schema": {"type": "string", "minLength": 1},
    }
    upload_batch_id_schema = definitions.upload_batch_schema()
    tool_parameter = {
        "name": "tool_name",
        "in": "path",
        "required": True,
        "description": "A registered read-tool name returned by listTools.",
        "schema": {
            "type": "string",
            "pattern": "^[a-z][a-z0-9_]*$",
        },
    }

    def json_content(schema):
        return {"content": {"application/json": {"schema": schema}}}

    error_response = {
        "description": "The request failed. Inspect error.code and request_id.",
        **json_content({"$ref": "#/components/schemas/Error"}),
    }
    paths: dict[str, Any] = {
        "/api/v1": {
            "get": {
                "operationId": "discoverApi",
                "summary": "Discover the external-agent API",
                "description": (
                    "Start here when given only the versioned API base URL. Returns "
                    "the current contract_version alongside authenticated OpenAPI, "
                    "actor, tool-catalog, skill, and plan URLs. Discover contract_version "
                    "dynamically from this endpoint or POST /api/v1/plans rather than hardcoding it."
                ),
                "tags": ["Discovery"],
                "responses": {
                    "200": {
                        "description": "Current version discovery links.",
                        **json_content({"type": "object"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/client-skill.md": {
            "get": {
                "operationId": "downloadClientSkill",
                "summary": "Download the minimal client skill",
                "description": (
                    "Returns a short, copyable SKILL.md that teaches a client to "
                    "start with live discovery, verify the actor, and follow the "
                    "authoritative OpenAPI and plan contracts. It intentionally "
                    "does not duplicate action schemas or permission rules."
                ),
                "tags": ["Discovery"],
                "responses": {
                    "200": {
                        "description": "Canonical minimal client skill.",
                        "content": {"text/markdown": {"schema": {"type": "string"}}},
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/connector-skill.md": {
            "get": {
                "operationId": "downloadConnectorSkill",
                "summary": "Download the deterministic connector builder skill",
                "description": (
                    "Returns a copyable runbook for AI-bootstrapped, deterministic-runtime "
                    "external API connectors: MCP setup, primitive selection (including "
                    "immutable TaskHistory patterns), dynamic contract_version discovery, "
                    "quiet notify='on_failure' execution, and HTTP 422 draft cleanup."
                ),
                "tags": ["Discovery"],
                "responses": {
                    "200": {
                        "description": "Canonical Connector Builder skill.",
                        "content": {"text/markdown": {"schema": {"type": "string"}}},
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/me": {
            "get": {
                "operationId": "getCurrentActor",
                "summary": "Describe the API actor",
                "description": (
                    "Call first to verify the bearer key, its user identity, and "
                    "its external-plan capabilities. These provider-free capabilities "
                    "are independent of the site's model-provider access setting. "
                    "The user object also identifies the actor's editable personal "
                    "Page, which intentionally may not appear in workspace search."
                ),
                "tags": ["Discovery"],
                "responses": {
                    "200": {
                        "description": "Authenticated user and capabilities.",
                        **json_content({"$ref": "#/components/schemas/Actor"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/tools": {
            "get": {
                "operationId": "listTools",
                "summary": "List permission-bounded read tools",
                "description": (
                    "Returns every available tool with its JSON input schema. Tool "
                    "calls run as the bearer-key user and may only inspect data that "
                    "user can access. Inspect the selected tool's exact input_schema "
                    "instead of guessing argument names. Reuse one Plan for saved answers and workspace changes; clients organizing files should fetch "
                    "get_guidelines task=filing before analyzing files. Use returned "
                    "hash: references only as allowed by the selected plan contract."
                ),
                "tags": ["Discovery"],
                "parameters": [
                    {
                        "name": "names",
                        "in": "query",
                        "required": False,
                        "description": (
                            "Optional comma-separated or repeated exact tool names. "
                            "Use this to retrieve only selected definitions."
                        ),
                        "schema": {"type": "array", "items": {"type": "string"}},
                        "style": "form",
                        "explode": True,
                    },
                    {
                        "name": "view",
                        "in": "query",
                        "required": False,
                        "description": (
                            "Use names for a compact array of exact registered names; "
                            "the default full view includes input and output schemas."
                        ),
                        "schema": {
                            "type": "string",
                            "enum": ["full", "names"],
                            "default": "full",
                        },
                    },
                ],
                "responses": {
                    "200": {
                        "description": "Read-tool catalog and reference format.",
                        **json_content(
                            {
                                "type": "object",
                                "required": [
                                    "tools",
                                    "view",
                                    "selected_count",
                                    "reference_format",
                                    "execution_envelope",
                                ],
                                "properties": {
                                    "tools": {
                                        "type": "array",
                                        "items": {
                                            "oneOf": [
                                                {
                                                    "$ref": "#/components/schemas/ToolDefinition"
                                                },
                                                {"type": "string"},
                                            ]
                                        },
                                    },
                                    "view": {
                                        "type": "string",
                                        "enum": ["full", "names"],
                                    },
                                    "selected_count": {"type": "integer"},
                                    "reference_format": {"type": "string"},
                                    "execution_envelope": {"type": "object"},
                                },
                            }
                        ),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans": {
            "get": {
                "operationId": "listPlans",
                "summary": "List the actor's external plans",
                "description": (
                    "Returns compact external-API plan summaries owned by the "
                    "authenticated actor in reverse chronological order, optionally "
                    "filtered by status and paginated with next_cursor. Proposals "
                    "are omitted; call getPlan with include_proposal=true to inspect "
                    "a specific proposal."
                ),
                "tags": ["Plans"],
                "parameters": [
                    {
                        "name": "status",
                        "in": "query",
                        "required": False,
                        "description": "Optional lifecycle status filter.",
                        "schema": {
                            "type": "string",
                            "enum": [
                                "draft",
                                "ready",
                                "revising",
                                "running",
                                "complete",
                                "failed",
                                "undoing",
                                "undo_failed",
                            ],
                        },
                    },
                    {
                        "name": "limit",
                        "in": "query",
                        "required": False,
                        "description": "Maximum number of plans to return (1-50, default 20).",
                        "schema": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 50,
                            "default": 20,
                        },
                    },
                    {
                        "name": "cursor",
                        "in": "query",
                        "required": False,
                        "description": "Opaque next_cursor token from a previous listPlans response.",
                        "schema": {"type": "string", "minLength": 1, "maxLength": 2048},
                    },
                ],
                "responses": {
                    "200": {
                        "description": "Paginated list of external plans.",
                        **json_content({"$ref": "#/components/schemas/PlanList"}),
                    },
                    "default": error_response,
                },
            },
            "post": {
                "operationId": "createPlan",
                "summary": "Create an AI plan draft",
                "description": (
                    "Starts a durable provider-free workspace. Creation does not run "
                    "a model or change workspace data. Reuse the same Plan for questions, "
                    "creation, updates, and filing. Keep the returned opaque ID for Plan-scoped "
                    "read tools and uploads when supported. Follow the returned "
                    "contract_url, submit_url, and status_url exactly instead of "
                    "reconstructing those lifecycle paths."
                ),
                "tags": ["Plans"],
                "requestBody": {
                    "required": True,
                    **json_content(
                        definitions.create_plan_request_schema()
                    ),
                },
                "responses": {
                    "201": {
                        "description": "New draft plan.",
                        **json_content({"$ref": "#/components/schemas/Plan"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/execute": {
            "post": {
                "operationId": "executePlan",
                "summary": "Execute a submitted plan when auto-execution is enabled",
                "description": (
                    "Available when capabilities.execute_plan is true (either via "
                    "site+user automatic plan execution on API/MCP, or an experiments "
                    "installation's designated remote MCP admin agent). Supply the "
                    "proposal_fingerprint from submit and a stable operation_id; "
                    "repeat the exact request after an ambiguous timeout, then poll "
                    "getPlan. Proposals with update_form_schema, needs_review, issues, "
                    "or require_review=true pause in ready state for browser review. "
                    "Returns a compact plan receipt without echoing the full proposal."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "requestBody": {"required": True, **json_content({
                    "type": "object", "additionalProperties": False,
                    "required": ["proposal_fingerprint", "operation_id"],
                    "properties": {
                        "proposal_fingerprint": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                        "operation_id": {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,128}$"},
                    },
                })},
                "responses": {
                    "202": {"description": "Durable operation accepted or recovered.", **json_content({
                        "type": "object", "required": ["plan", "operation"],
                        "properties": {
                            "plan": {"$ref": "#/components/schemas/Plan"},
                            "operation": {"$ref": "#/components/schemas/PlanOperation"},
                        },
                    })},
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}": {
            "get": {
                "operationId": "getPlan",
                "summary": "Get plan state",
                "description": (
                    "Checks draft/ready/running/complete state, finalized files, "
                    "pending uploads, contract and browser-review URLs, execution "
                    "outcomes, and optionally the submitted execution-normalized "
                    "proposal. Pass include_proposal=false for compact polling "
                    "without re-sending the full proposal. The plan ID is the "
                    "top-level id field in every plan response."
                ),
                "tags": ["Plans"],
                "parameters": [
                    plan_parameter,
                    {
                        "name": "include_proposal",
                        "in": "query",
                        "required": False,
                        "description": (
                            "Include the full public proposal body. Set to false "
                            "for compact status and execution-outcome polling."
                        ),
                        "schema": {"type": "boolean", "default": True},
                    },
                ],
                "responses": {
                    "200": {
                        "description": "Current plan state.",
                        **json_content({"$ref": "#/components/schemas/Plan"}),
                    },
                    "default": error_response,
                },
            },
            "delete": {
                "operationId": "deletePlan",
                "summary": "Delete an idle external plan",
                "description": (
                    "Permanently deletes a creator-owned external plan and any "
                    "unreferenced staged uploads when the plan is idle (not "
                    "running, revising, or waiting on a pending schema migration)."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "responses": {
                    "200": {
                        "description": "Plan deleted.",
                        **json_content({"$ref": "#/components/schemas/PlanDeleteReceipt"}),
                    },
                    "default": error_response,
                },
            },
        },
        "/api/v1/plans/{plan_id}/contract": {
            "get": {
                "operationId": "getPlanContract",
                "summary": "Get the final proposal contract",
                "description": (
                    "Fetch immediately before constructing the final response. For "
                    "uploaded files, fetch after finalization. The response is "
                    "plan-, user-, file-, and permission-specific; its "
                    "proposal_schema, workflow_rules, reference_rules, and "
                    "required_file_refs are authoritative."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "responses": {
                    "200": {
                        "description": "Current proposal and permission contract.",
                        **json_content({"$ref": "#/components/schemas/PlanContract"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/uploads": {
            "post": {
                "operationId": "createUploadSessions",
                "summary": "Create resumable file upload sessions",
                "description": (
                    "For a draft Plan, declare one or more local files. For "
                    "each response entry, PUT exactly the declared bytes and content "
                    "type to session_url, treating that URL as a short-lived secret "
                    "and not forwarding the Lagniappe bearer key. Then call "
                    "finalizeUploads before starting another batch or submitting."
                ),
                "tags": ["Uploads"],
                "parameters": [plan_parameter],
                "requestBody": {
                    "required": True,
                    **json_content(
                        definitions.upload_request_schema()
                    ),
                },
                "responses": {
                    "201": {
                        "description": "Upload sessions in request-array order.",
                        **json_content(
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": [
                                    "plan_id",
                                    "upload_batch_id",
                                    "uploads",
                                ],
                                "properties": {
                                    "plan_id": {"type": "string"},
                                    "upload_batch_id": upload_batch_id_schema,
                                    "uploads": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "additionalProperties": False,
                                            "required": [
                                                "index",
                                                "filename",
                                                "session_url",
                                                "chunk_size",
                                            ],
                                            "properties": {
                                                "index": {
                                                    "type": "integer",
                                                    "minimum": 0,
                                                },
                                                "filename": {"type": "string"},
                                                "session_url": {
                                                    "type": "string",
                                                    "format": "uri",
                                                },
                                                "chunk_size": {
                                                    "type": "integer",
                                                    "minimum": 1,
                                                },
                                            },
                                        },
                                    },
                                },
                            }
                        ),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/uploads/finalize": {
            "post": {
                "operationId": "finalizeUploads",
                "summary": "Finalize staged uploads",
                "description": (
                    "After every session upload completes, return the exact "
                    "upload_batch_id issued with those sessions. The server verifies "
                    "that batch is still authoritative before attaching files to the "
                    "draft. Repeating the same finalized identity simply returns state."
                ),
                "tags": ["Uploads"],
                "parameters": [plan_parameter],
                "requestBody": {
                    "required": True,
                    **json_content(
                        definitions.finalize_request_schema()
                    ),
                },
                "responses": {
                    "200": {
                        "description": "Plan with finalized file metadata.",
                        **json_content({"$ref": "#/components/schemas/Plan"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/uploads/from-url": {
            "post": {
                "operationId": "uploadFromUrl",
                "summary": "Stage a verified public HTTPS raster image into a draft Plan",
                "description": (
                    "Downloads a public HTTPS JPEG, PNG, GIF, or WebP image (at most 10 MiB) "
                    "through the server's SSRF-hardened image fetch boundary, verifies its "
                    "raster image bytes, and stages it as an unattached Plan File for use in "
                    "set_page_image (file_usage='page_image'), page-image submission, or "
                    "inline document_markdown images (file_usage='document_image')."
                ),
                "tags": ["Uploads"],
                "parameters": [plan_parameter],
                "requestBody": {
                    "required": True,
                    **json_content(definitions.upload_from_url_request_schema()),
                },
                "responses": {
                    "201": {
                        "description": "The staged File reference and updated draft Plan.",
                        **json_content(
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["file", "plan"],
                                "properties": {
                                    "file": {"$ref": "#/components/schemas/PlanFile"},
                                    "plan": {"$ref": "#/components/schemas/Plan"},
                                },
                            }
                        ),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/tools/{tool_name}": {
            "post": {
                "operationId": "executeTool",
                "summary": "Run one permission-bounded read tool",
                "description": (
                    "Runs one listTools definition during interactive planning. "
                    "Completed answers and ready proposals may "
                    "continue reading for conversational refinement. Put that "
                    "definition's complete input in the "
                    "top-level arguments object. Other top-level fields are rejected. "
                    "Calls read permitted workspace data only; independent calls may "
                    "be made in parallel. A handler-level failure returns HTTP 422 "
                    "with error.code=tool_error and corrective details rather than a "
                    "success-shaped result."
                ),
                "tags": ["Tools"],
                "parameters": [plan_parameter, tool_parameter],
                "requestBody": {
                    "required": True,
                    **json_content(
                        {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "arguments": {
                                    "type": "object",
                                    "default": {},
                                }
                            },
                        }
                    ),
                },
                "responses": {
                    "200": {
                        "description": "The tool result in the result field.",
                        **json_content({"type": "object"}),
                    },
                    "422": {
                        "description": (
                            "The selected tool rejected its arguments or could not "
                            "produce a result. Inspect error.message and error.details."
                        ),
                        **json_content({"$ref": "#/components/schemas/Error"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/artifacts": {
            "post": {
                "operationId": "createArtifact",
                "summary": "Submit an interactive HTML artifact for attachment to a Page",
                "description": (
                    "Use a dedicated draft Plan with instructions and without uploads. Supply the hash reference of "
                    "an editable Page, a name, and HTML with bundled CSS, JavaScript, and data. "
                    "The artifact is created in the Page's Files section when the Plan executes. "
                    "Use submitPlan with a create_artifact action for mixed proposals."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "requestBody": {"required": True, **json_content(definitions.artifact_request_schema())},
                "responses": {
                    "200": {
                        "description": "Compact receipt for the artifact proposal.",
                        **json_content({"$ref": "#/components/schemas/SubmissionReceipt"}),
                    },
                    "default": error_response,
                },
            },
            "patch": {
                "operationId": "updateArtifact",
                "summary": "Submit an in-place update for an existing interactive HTML artifact",
                "description": (
                    "Use a draft Plan to update an editable existing interactive HTML artifact File in place without "
                    "recreating the File or breaking its hash, ownership, or any published public URL. Supply the "
                    "artifact File hash plus either full replacement html or ordered search-and-replace edits "
                    "(and an optional new display name). Standard auto-execution pauses in ready state for browser "
                    "confirmation when updating a published public artifact. Use submitPlan with an update_artifact "
                    "action for mixed proposals."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "requestBody": {"required": True, **json_content(definitions.update_artifact_request_schema())},
                "responses": {
                    "200": {
                        "description": "Compact receipt for the artifact update proposal.",
                        **json_content({"$ref": "#/components/schemas/SubmissionReceipt"}),
                    },
                    "default": error_response,
                },
            },
        },
        "/api/v1/plans/{plan_id}/page-image": {
            "post": {
                "operationId": "pageImage",
                "summary": "Submit a standalone Page Image add or remove Plan",
                "description": (
                    "Use a draft Plan to submit a standalone set_page_image (operation=add) or "
                    "remove_page_image (operation=remove) proposal. Supply an exact editable Page hash "
                    "and, for add, the hash of a verified raster image File (at most 10 MiB) staged in "
                    "the Plan or viewable in the workspace. Standard auto-execution pauses in ready state "
                    "for browser confirmation when removing a Page Image or replacing an existing Page Image. "
                    "Use submitPlan with set_page_image/remove_page_image actions for mixed proposals."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "requestBody": {"required": True, **json_content(definitions.page_image_request_schema())},
                "responses": {
                    "200": {
                        "description": "Compact receipt for the Page Image proposal.",
                        **json_content({"$ref": "#/components/schemas/SubmissionReceipt"}),
                    },
                    "default": error_response,
                },
            }
        },
        "/api/v1/plans/{plan_id}/submit": {
            "post": {
                "operationId": "submitPlan",
                "summary": "Validate and publish the final proposal",
                "description": (
                    "Requires the current contract and no pending uploads. Updates and creation "
                    "do not require files. Supply file_usage for every upload; only organize files "
                    "require summaries and placement. Empty actions save an answer, only after "
                    "the user requests saving. A mutation proposal becomes ready for review. "
                    "When capabilities.execute_plan is true, pass execute=true and a stable "
                    "operation_id to save and start safe execution in one step (proposals with "
                    "update_form_schema, delete actions, remove_page_image, replacing set_page_image, "
                    "update_artifact targeting a published public artifact, "
                    "needs_review, issues, or require_review=true pause in "
                    "ready state for browser review). Pass require_review=true to force browser "
                    "review for a specific request. Repeating the same result is accepted; "
                    "a later valid mutation proposal replaces the saved result until execution "
                    "begins. Revise the complete result and submit it again. Direct the user to "
                    "preview_url in the authenticated website to review and approve changes."
                ),
                "tags": ["Plans"],
                "parameters": [plan_parameter],
                "requestBody": {
                    "required": True,
                    **json_content(
                        definitions.submission_request_schema()
                    ),
                },
                "responses": {
                    "200": {
                        "description": (
                            "Compact publication receipt. Present preview_url to the user "
                            "for browser review; retain review_url as the canonical full "
                            "URL. Fetch status_url for detailed plan state. When execute=true "
                            "starts execution, operation and execution.started=true are included; "
                            "when safety-paused, execution.started is false with a reason."
                        ),
                        **json_content(
                            {"$ref": "#/components/schemas/SubmissionReceipt"}
                        ),
                    },
                    "422": {
                        "description": (
                            "Invalid submission. Independent wrapper and schema "
                            "failures are returned together in "
                            "error.details.errors; later semantic failures retain "
                            "the concise Error envelope."
                        ),
                        **json_content({"$ref": "#/components/schemas/Error"}),
                    },
                    "default": error_response,
                },
            }
        },
    }
    # The plan-free endpoint has exactly the same argument and result boundary,
    # but no report lifecycle, owner lookup, or per-Plan budget.
    plan_free = deepcopy(paths["/api/v1/plans/{plan_id}/tools/{tool_name}"]["post"])
    plan_free.update(
        operationId="readWorkspaceTool",
        parameters=[tool_parameter],
        description="Run a permission-bounded read without creating a Plan or saving an answer. Use the same arguments/result envelope as Plan-scoped reads. Normal authentication, revocation, and general rate limits apply on every call.",
    )
    paths["/api/v1/tools/{tool_name}"] = {"post": plan_free}
    paths["/api/v1/document-images/{entity_id}/{image_name}"] = {
        "get": {
            "operationId": "getDocumentImagePreview",
            "summary": "Download a bounded Page or Project image preview",
            "description": (
                "Return a bounded JPEG, PNG, or WebP visual preview (at most "
                "1024 px on its longest edge and 512 KiB) for a viewable Page "
                "Photo ('page_image') or live embedded Page/Project document "
                "image ('image_...'). Discover exact URLs via the "
                "get_document_images read tool."
            ),
            "tags": ["Tools"],
            "parameters": [
                {
                    "name": "entity_id",
                    "in": "path",
                    "required": True,
                    "description": "The 12-character hash (or hash:<12-character-hash>) of the viewable Page or Project.",
                    "schema": {"type": "string", "pattern": "^(?:hash:)?[0-9a-z]{12}$"},
                },
                {
                    "name": "image_name",
                    "in": "path",
                    "required": True,
                    "description": "Either 'page_image' (for a Page Photo) or an embedded document image asset name ('image_...').",
                    "schema": {"type": "string", "pattern": "^(?:page_image|image_[A-Za-z0-9_-]{1,100})$"},
                },
            ],
            "responses": {
                "200": {
                    "description": "Bounded raster image preview bytes.",
                    "content": {
                        "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                        "image/png": {"schema": {"type": "string", "format": "binary"}},
                        "image/webp": {"schema": {"type": "string", "format": "binary"}},
                    },
                },
                "default": error_response,
            },
        }
    }
    paths["/api/v1/answer-context"] = {
        "get": {
            "operationId": "answerQuestion",
            "summary": "Get plan-free answering guidance",
            "description": "The client model answers using authorized read tools, then offers to save. This endpoint creates no report/session and invokes no model. Start a Plan only after save consent.",
            "tags": ["Tools"],
            "responses": {
                "200": {
                    "description": "Current date, timezone, personal Page, report_created=false and workflow_rules.",
                    **json_content({"$ref": "#/components/schemas/AnswerContext"}),
                },
                "default": error_response,
            },
        }
    }
    contract_get: dict[str, Any] = paths["/api/v1/plans/{plan_id}/contract"]["get"]
    contract_get["parameters"].extend(
        [
            {
                "name": "view",
                "in": "query",
                "schema": {"enum": list(definitions.CONTRACT_VIEWS), "default": definitions.DEFAULT_CONTRACT_VIEW},
                "description": "summary omits the proposal schema; schema returns only exact schemas and submission metadata for follow-ups using previously obtained plan context.",
            },
            {
                "name": "actions",
                "in": "query",
                "schema": {"type": "string"},
                "allowEmptyValue": True,
                "description": "Comma-separated allowed action names for selected schemas. Pass actions= for a saved-answer schema with no changes. Omit for all schemas in full/schema views, or no schema in summary view. This is context selection, not a permission change.",
            },
        ]
    )
    
    document = {
        "openapi": "3.1.0",
        "info": {
            "title": f"{app_name} External Agent API",
            "version": "1.0.0",
            "description": (
                "Use one provider-free Plan for workspace questions, creation, updates, and filing. "
                "Answer ordinary questions with answer-context and plan-free read tools. Only save "
                "answers when requested. Requested mutations require a proposal. Start with compact "
                "context; load selected action schemas and get_guidelines task=filing for artifacts. "
                "Classify every upload in file_usage as evidence, organize, page_image, or document_image. Only organize files "
                "require an attachment, one summary and two retrieval terms; page_image files must be used in "
                "set_page_image; document_image files must be embedded inline in create_page, append_page_document, "
                "or replace_page_document document_markdown via ![alt](doc-image:hash:<12-character-hash>). The server does not call a model "
                "to complete or repair external proposals. Proposals require authenticated browser approval "
                "unless capabilities.execute_plan is enabled for this installation and user, in which case "
                "safe proposals may be executed through executePlan or submitPlan(execute=true, operation_id=...). "
                "Proposals with update_form_schema, delete actions, remove_page_image, replacing set_page_image, "
                "update_artifact targeting a published public artifact, "
                "needs_review, issues, or require_review=true always "
                "pause in ready state for browser review. Reuse a Plan "
                "for revisions until execution begins; follow returned lifecycle URLs."

            ),
        },
        "servers": [{"url": server_url.rstrip("/")}],
        "security": [{"bearerAuth": []}],
        "tags": [
            {"name": "Discovery", "description": "Actor and tool discovery."},
            {"name": "Plans", "description": "Draft and review lifecycle."},
            {"name": "Uploads", "description": "Draft plan-file staging."},
            {"name": "Tools", "description": "Permission-bounded reads."},
        ],
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "A shown-once user API key generated in Settings.",
                }
            },
            "schemas": {
                "Error": {
                    "type": "object",
                    "required": ["error", "request_id"],
                    "properties": {
                        "error": {
                            "type": "object",
                            "required": ["code", "message"],
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                                "details": {
                                    "type": "object",
                                    "properties": {
                                        "errors": {
                                            "type": "array",
                                            "maxItems": definitions.MAX_VALIDATION_ERRORS,
                                            "items": {
                                                "$ref": "#/components/schemas/ValidationErrorDetail"
                                            },
                                        }
                                    },
                                    "additionalProperties": True,
                                },
                            },
                        },
                        "request_id": {"type": "string"},
                    },
                },
                "ValidationErrorDetail": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["code", "path", "message"],
                    "properties": {
                        "code": {"type": "string"},
                        "path": {"type": "string"},
                        "message": {"type": "string"},
                        "expected": {},
                    },
                },
                "Actor": definitions.actor_schema(),
                "AnswerContext": {
                    "type": "object", "additionalProperties": False,
                    "required": ["current_date", "timezone", "personal_page", "report_created", "workflow_rules"],
                    "properties": {
                        "current_date": {"type": "string"}, "timezone": {"type": "string"},
                        "personal_page": {"type": "object"}, "report_created": {"const": False},
                        "workflow_rules": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "PlanFile": {
                    "additionalProperties": False,
                    "type": "object",
                    "required": ["ref", "name", "filename", "mimetype", "size"],
                    "properties": {
                        "ref": {
                            "type": "string",
                            "pattern": "^hash:[A-Za-z0-9_-]{12}$",
                        },
                        "name": {"type": "string"},
                        "filename": {"type": "string"},
                        "mimetype": {"type": "string"},
                        "size": {"type": "integer", "minimum": 0},
                    },
                },
                "Plan": {
                    "additionalProperties": False,
                    "type": "object",
                    "required": [
                        "id",
                        "status",
                        "name",
                        "instructions",
                        "files",
                        "uploads_pending",
                        "upload_batch_id",
                        "contract_version",
                        "contract_url",
                        "submit_url",
                        "status_url",
                        "preview_url",
                        "review_url",
                    ],
                    "properties": {
                        "id": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": [
                                "draft",
                                "ready",
                                "revising",
                                "running",
                                "complete",
                                "failed",
                                "undoing",
                                "undo_failed",
                            ],
                        },
                        "name": {"type": "string"},
                        "instructions": {"type": "string"},
                        "output_kind": {"enum": ["answer", "proposal", None]},
                        "file_usage": file_usage_schema(),
                        "files": {
                            "type": "array",
                            "maxItems": definitions.MAX_PLAN_FILES,
                            "items": {"$ref": "#/components/schemas/PlanFile"},
                        },
                        "uploads_pending": {"type": "boolean"},
                        "correction": {"type": ["object", "null"]},
                        "superseded_by": {"type": ["string", "null"]},
                        "require_review": {"type": "boolean"},
                        "upload_batch_id": {
                            "oneOf": [
                                upload_batch_id_schema,
                                {"type": "null"},
                            ],
                            "description": (
                                "The current or most recently finalized upload batch "
                                "identity, retained so an uncertain finalize response "
                                "can be resolved without replaying the write."
                            ),
                        },
                        "contract_version": {
                            "type": "integer",
                            "const": definitions.CONTRACT_VERSION,
                        },
                        "contract_url": {"type": "string", "format": "uri"},
                        "submit_url": {"type": "string", "format": "uri"},
                        "status_url": {"type": "string", "format": "uri"},
                        "preview_url": {
                            "type": "string",
                            "format": "uri",
                            "description": (
                                "Preferred human-facing browser-session URL for the "
                                "plan creator; it redirects to the full review report."
                            ),
                        },
                        "review_url": {
                            "type": "string",
                            "format": "uri",
                            "description": "Canonical full browser report URL.",
                        },
                        "proposal": {
                            "oneOf": [{"type": "object"}, {"type": "null"}],
                            "description": (
                                "The public submission representation: existing "
                                "entities use hash: references and generated rich "
                                "text uses Markdown. A reusable plan's proposal may "
                                "be edited and submitted again."
                            ),
                        },
                        "execution": {
                            "type": ["object", "null"],
                            "description": "Proposal action outcomes and permission-rechecked result entity references; no private ledger data. Absent for saved answers.",
                        },
                        "action_summary": {"$ref": "#/components/schemas/ActionSummary"},
                        "original_brief": {
                            "type": ["object", "null"],
                            "description": "Initial name/instructions, retained when the current brief is revised.",
                        },
                    },
                },
                "PlanList": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["plans", "returned_count", "has_more", "next_cursor"],
                    "properties": {
                        "plans": {
                            "type": "array",
                            "maxItems": 50,
                            "items": {"$ref": "#/components/schemas/Plan"},
                        },
                        "returned_count": {"type": "integer", "minimum": 0, "maximum": 50},
                        "has_more": {"type": "boolean"},
                        "next_cursor": {"type": ["string", "null"]},
                    },
                },
                "PlanDeleteReceipt": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["deleted", "id"],
                    "properties": {
                        "deleted": {"const": True},
                        "id": {"type": "string"},
                    },
                },
                "PlanOperation": {
                    "type": "object", "required": ["id", "status"],
                    "properties": {"id": {"type": "string"}, "status": {"type": "string"}},
                    "additionalProperties": False,
                },
                "ActionSummary": {
                    "type": "object",
                    "required": ["total", "by_type"],
                    "properties": {
                        "total": {"type": "integer", "minimum": 0},
                        "by_type": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}},
                        "maximum": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                "PlanSubmissionFormat": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "method",
                        "url",
                        "contract_version",
                        "body",
                        "rule",
                    ],
                    "properties": {
                        "method": {"type": "string", "const": "POST"},
                        "url": {"type": "string", "format": "uri"},
                        "contract_version": {
                            "type": "integer",
                            "const": definitions.CONTRACT_VERSION,
                        },
                        "body": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["contract_version", "proposal", "file_usage"],
                            "properties": {
                                "contract_version": {
                                    "type": "integer",
                                    "const": definitions.CONTRACT_VERSION,
                                },
                                "file_usage": {"type": "array", "maxItems": 0},
                                "proposal": {"type": "object", "maxProperties": 0},
                            },
                        },
                        "rule": {"type": "string"},
                    },
                },
                "PlanContract": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "contract_version",
                        "current_date",
                        "timezone",
                        "personal_page",
                        "submission_format",
                        "proposal_schema",
                    "file_usage_schema",
                        "schema_scope",
                        "schema_actions",
                        "schema_instructions",
                        "permissions",
                        "required_file_refs",
                        "upload_inventory",
                        "file_checklist",
                        "guidance_requirements",
                        "uploads_supported",
                        "workflow_rules",
                        "reference_rules",
                        "limits",
                        "payload_sizes",
                    ],
                    "properties": {
                        "contract_version": {
                            "type": "integer",
                            "const": definitions.CONTRACT_VERSION,
                        },
                        "current_date": {"type": "string", "format": "date"},
                        "timezone": {"type": "string"},
                        "personal_page": {"type": "object"},
                        "submission_format": {
                            "$ref": "#/components/schemas/PlanSubmissionFormat"
                        },
                        "proposal_schema": {"type": ["object", "null"]},
                        "file_usage_schema": {"type": "object"},
                        "schema_scope": {"enum": ["full", "selected", "summary"]},
                        "schema_actions": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "schema_instructions": {"type": "string"},
                        "permissions": {"type": "object"},
                        "required_file_refs": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "upload_inventory": {
                            "oneOf": [{"type": "object"}, {"type": "null"}]
                        },
                        "file_checklist": {
                            "type": "array",
                            "items": {"type": "object"},
                        },
                        "guidance_requirements": {"type": "object"},
                        "uploads_supported": {"type": "boolean"},
                        "workflow_rules": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "reference_rules": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "limits": {"type": "object"},
                        "payload_sizes": {"type": "object"},
                    },
                },
                "SubmissionReceipt": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "id",
                        "status",
                        "preview_url",
                        "review_url",
                        "status_url",
                        "contract_version",
                        "proposal_fingerprint",
                    ],
                    "properties": {
                        "id": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": ["ready", "running", "complete"],
                        },
                        "preview_url": {"type": "string", "format": "uri"},
                        "review_url": {"type": "string", "format": "uri"},
                        "status_url": {"type": "string", "format": "uri"},
                        "contract_version": {
                            "type": "integer",
                            "const": definitions.CONTRACT_VERSION,
                        },
                        "action_summary": {"$ref": "#/components/schemas/ActionSummary"},
                        "proposal_fingerprint": {
                            "oneOf": [
                                {"type": "string", "minLength": 1},
                                {"type": "null"},
                            ],
                            "description": (
                                "Digest of the validated normalized proposal. It may "
                                "differ from a digest of the raw request body."
                            ),
                        },
                        "operation": {"$ref": "#/components/schemas/PlanOperation"},
                        "execution": {
                            "type": "object",
                            "required": ["started"],
                            "properties": {
                                "started": {"type": "boolean"},
                                "reason": {"type": "string"},
                            },
                        },
                    },
                },
                "UploadFile": definitions.upload_file_schema(),
                "ToolDefinition": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "name",
                        "description",
                        "input_schema",
                        "output_schema",
                        "result_paths",
                    ],
                    "properties": {
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "input_schema": {"type": "object"},
                        "output_schema": {
                            "type": "object",
                            "description": (
                                "Schema for a successful direct shared-tool value. "
                                "REST places it beneath the success result field."
                            ),
                        },
                        "result_paths": {
                            "type": "object",
                            "description": (
                                "JSON paths for the primary entity or collection "
                                "and any pagination metadata within result."
                            ),
                        },
                    },
                },
            },
        },
        "paths": paths,
    }
    schemas: dict[str, Any] = document["components"]["schemas"]
    schema_keys = definitions.SCHEMA_CONTRACT_FIELDS
    schemas["PlanSchemaContract"] = {
        "type": "object", "additionalProperties": False,
        "required": list(schema_keys),
        "properties": {
            key: ({"type": "object"} if key == "proposal_schema" else schemas["PlanContract"]["properties"][key])
            for key in schema_keys
        },
    }
    contract_get["responses"]["200"]["content"]["application/json"]["schema"] = {
        "oneOf": [
            {"$ref": "#/components/schemas/PlanContract"},
            {"$ref": "#/components/schemas/PlanSchemaContract"},
        ],
    }
    return document
