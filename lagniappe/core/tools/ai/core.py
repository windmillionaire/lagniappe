"""Gemini AI client wrapper for content and image generation."""

from collections.abc import Callable, Mapping, Sequence
from io import BytesIO
import json
import re
from threading import Lock
from typing import TYPE_CHECKING, Never, Unpack, cast, overload

if TYPE_CHECKING:
    from ...entities.user import User
    from ...properties.file_assets import FilePart
    from .prompt import Prompt

from google import genai
from google.genai import types

from lagniappe import CONFIG

from ... import exceptions
from .settings import RuntimeAISettings, runtime_ai_settings
from .provider_policy import (
    ReportOriginalsRejected,
    is_provider_quota_error as is_provider_quota_error,
    is_provider_transient_error as is_provider_transient_error,
    provider_error_details as provider_error_details,
    provider_error_message as provider_error_message,
    retry_http_options as retry_http_options,
)
from .provider_session import ContentRequest, ProviderSession, current_session
from .functions import (
    FUNCTION_TOOL,
    MAX_TOOL_ITERATIONS,
    build_function_tool,
    execute_function_calls,
    summarize_function_calls,
)
from .debug import ai_debug, debug_log, enabled as debug_enabled
from .observability import (
    GenerationObserver,
    current_execution_control,
    current_observer,
    generation_timing,
    mark_outcome,
)

type ModelValue = str | int | float | bool | None | list[ModelValue] | dict[str, ModelValue]


MINIMUM_SAFETY_SETTINGS = [
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        threshold=types.HarmBlockThreshold.BLOCK_ONLY_HIGH,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        threshold=types.HarmBlockThreshold.BLOCK_ONLY_HIGH,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
        threshold=types.HarmBlockThreshold.BLOCK_ONLY_HIGH,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        threshold=types.HarmBlockThreshold.BLOCK_ONLY_HIGH,
    ),
]

GOOGLE_SEARCH_TOOL = [types.Tool(google_search=types.GoogleSearch())]


TYPE_REGEX = re.compile(r"```(json|html|text)\s*([\s\S]*?)\s*```", re.MULTILINE)
REFERENCE_REGEX = re.compile(r"\[(?:\d+(?:\s*(?:,|-)\s*\d+)*)\]")

IMAGE_RESPONSE_MODALITIES = ["TEXT", "IMAGE"]
EMPTY_TEXT_RESPONSE_MESSAGE = "Model returned no text content."
BLOCKED_FINISH_REASONS = {
    "BLOCKED",
    "BLOCKLIST",
    "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_SAFETY",
    "PROHIBITED_CONTENT",
    "SAFETY",
    "SPII",
}
EMPTY_FINISH_REASONS = {"FINISH_REASON_UNSPECIFIED", "STOP"}
EMPTY_TEXT_RETRY_ATTEMPTS = 2
DEFERRED_AI_RETRY_ATTEMPTS = 2


def _raise_provider_error(
    error: Exception,
    *,
    extra_context: Mapping[str, object] | None = None,
) -> Never:
    if is_provider_quota_error(error):
        details = provider_error_details(error)
        context: dict[str, object] = {
            "ai_provider": {
                "quota_exhausted": True,
                "code": details.get("code"),
                "status": details.get("status"),
                "message": details.get("message"),
            }
        }
        if extra_context:
            context.update(extra_context)
        raise exceptions.AIQuotaError(
            "AI quota is temporarily exhausted. The report can retry shortly.",
            context=context,
        ) from error
    raise error


def _tool_loop_context(
    prompt: Prompt,
    tool_trace: Sequence[Mapping[str, object]],
    **extra: object,
) -> dict[str, object]:
    return {
        "ai_tool_loop": {
            "prompt_type": prompt.prompt_type,
            "search_enabled": prompt.search,
            "tools_enabled": prompt.tools,
            **extra,
            "trace": tool_trace,
        }
    }


def _run_image_request[T](call: Callable[[], T]) -> T:
    execution_control = current_execution_control()
    if execution_control is not None:
        execution_control.before_provider("initial")
    try:
        response = call()
    except Exception as e:
        if execution_control is not None:
            execution_control.ensure_active()
        raise exceptions.AIException(provider_error_message(e)) from e
    if execution_control is not None:
        execution_control.after_provider("initial")
    return response


def _make_generated_image(data: bytes, mime_type: str | None) -> GeneratedImage:
    output = GeneratedImage(data)
    output.seek(0)
    output.content_type = mime_type or "image/png"
    return output


def _is_imagen_model(model: str) -> bool:
    return str(model or "").startswith("imagen-")


def _image_prompt_text(prompt: Prompt) -> str:
    return "\n\n".join(part for part in (prompt.intro, prompt.build()) if part)


def _finish_reason_name(reason: object) -> str | None:
    """Normalize SDK enum and string finish reasons to their provider value."""
    if reason is None:
        return None
    value = getattr(reason, "value", reason)
    return str(value).rsplit(".", 1)[-1].upper()


def clean_json_references(obj: ModelValue) -> ModelValue:
    """Recursively remove numeric reference citations from JSON strings."""
    if isinstance(obj, dict):
        return {
            key: value if key in {"artifact_html", "edits"} else clean_json_references(value)
            for key, value in obj.items()
        }
    elif isinstance(obj, list):
        return [clean_json_references(item) for item in obj]
    elif isinstance(obj, str):
        return REFERENCE_REGEX.sub(r"", TYPE_REGEX.sub(r"\2", obj))
    return obj


def extract_first_json_value(response_text: str) -> str | None:
    """Return the first balanced JSON object or array from model output."""
    start = next(
        (index for index, char in enumerate(response_text) if char in "{["),
        None,
    )
    if start is None:
        return None

    stack = []
    in_string = False
    escaped = False
    for index, char in enumerate(response_text[start:], start):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
        elif char in "}]":
            if not stack or stack[-1] != char:
                return None
            stack.pop()
            if not stack:
                return response_text[start : index + 1]

    return None


_THINKING_LEVEL_MODEL_RE = re.compile(
    r"(?:^|/)gemini-(?:[3-9]|\d{2,})(?:\.|-|$)"
)
_ESCALATING_GUIDELINE_TASKS = frozenset(
    {
        "workspace_design",
        "import_migration",
        "schema_evolution",
        "category",
        "project",
        "page_form",
        "task_form",
    }
)
_ESCALATING_REPORT_ACTIONS = frozenset(
    {
        "create_form",
        "create_category",
        "create_project",
        "create_model_task",
        "update_form_schema",
        "create_artifact",
        "update_artifact",
    }
)


def _function_calls_require_thinking_escalation(
    function_calls: Sequence[object] | None,
) -> bool:
    """Return True when tool calls indicate multi-entity design or schema/artifact authoring."""
    for call in function_calls or ():
        if getattr(call, "name", None) != "get_guidelines":
            continue
        args = getattr(call, "args", None)
        if not isinstance(args, Mapping):
            continue
        selected_tasks: list[str] = []
        raw_task = args.get("task")
        if isinstance(raw_task, str):
            selected_tasks.append(raw_task.strip().casefold())
        raw_tasks = args.get("tasks")
        if isinstance(raw_tasks, (list, tuple, set)):
            selected_tasks.extend(
                str(item).strip().casefold() for item in raw_tasks if isinstance(item, str)
            )
        if any(task in _ESCALATING_GUIDELINE_TASKS for task in selected_tasks):
            return True
        if "report_actions" in selected_tasks:
            actions = args.get("actions")
            if isinstance(actions, (list, tuple, set)) and any(
                action in _ESCALATING_REPORT_ACTIONS for action in actions
            ):
                return True
    return False


def _uses_thinking_level_model(model: str | None) -> bool:
    if not model:
        return False
    return bool(_THINKING_LEVEL_MODEL_RE.search(model.strip().casefold()))


class GenAI:
    """Singleton wrapper around the Google GenAI client for Vertex AI."""

    _client: genai.Client | None = None
    _init_lock = Lock()

    @property
    def client(self) -> genai.Client:
        if not self._client:
            self.initialize()
        assert self._client is not None
        return self._client

    @classmethod
    def initialize(cls) -> None:
        """Initialize the GenAI client if not already connected."""
        with cls._init_lock:
            if cls._client:
                return

            cls._client = genai.Client(
                project=CONFIG.GOOGLE_CLOUD_PROJECT,
                location=CONFIG.AI_LOCATION,
                vertexai=True,
                http_options=retry_http_options(api_version="v1"),
                credentials=CONFIG.google_credentials,
            )

    @staticmethod
    def cleanup(response_text: str, output_format: str | None) -> ModelValue:
        """Strip code fences and numeric reference citations from model output.

        Args:
            response_text: Raw text from the model response.
            output_format: Expected format ("JSON" or other) for parsing.

        Returns:
            Parsed JSON object or cleaned text string.
        """
        if output_format == "JSON":
            response_text = response_text.strip()
            if fenced := TYPE_REGEX.fullmatch(response_text):
                response_text = fenced[2]
            try:
                result = json.loads(response_text)
            except json.JSONDecodeError as exc:
                extracted_json = extract_first_json_value(response_text)
                if extracted_json and extracted_json != response_text:
                    try:
                        result = json.loads(extracted_json)
                    except json.JSONDecodeError:
                        pass
                    else:
                        return clean_json_references(result)
                raise exceptions.AIException(
                    f"Invalid JSON response from model. AI response: {response_text}"
                ) from exc
            result = clean_json_references(result)
        else:
            result = REFERENCE_REGEX.sub(r"", TYPE_REGEX.sub(r"\2", response_text).strip())
        return result

    @staticmethod
    def create_config(
        prompt: Prompt, *, model: str | None = None, **overrides: object
    ) -> types.GenerateContentConfig:
        """Build a GenerateContentConfig from a Prompt's settings."""
        execution_control = current_execution_control()
        service_tier_headers = (
            {
                "X-Vertex-AI-LLM-Request-Type": "shared",
                "X-Vertex-AI-LLM-Shared-Request-Type": prompt.service_tier,
            }
            if prompt.service_tier in {"priority", "flex"}
            else None
        )
        config: dict[str, object] = {
            "http_options": retry_http_options(
                attempts=(DEFERRED_AI_RETRY_ATTEMPTS if execution_control else None),
                headers=service_tier_headers,
            ),
            "safety_settings": MINIMUM_SAFETY_SETTINGS,
        }
        if prompt.intro:
            config["system_instruction"] = prompt.intro

        # Google Search and function declarations must live on one types.Tool; separate
        # Tool entries disable AFC and can yield UNEXPECTED_TOOL_CALL for google_search
        # on follow-up turns (see googleapis/python-genai#58).
        function_tool = None
        if prompt.tools:
            if isinstance(prompt.tools, list):
                function_tool = build_function_tool(*prompt.tools)
            else:
                function_tool = FUNCTION_TOOL

        if prompt.search and function_tool:
            config["tools"] = [
                types.Tool(
                    google_search=types.GoogleSearch(),
                    function_declarations=function_tool.function_declarations,
                )
            ]
        elif prompt.search:
            config["tools"] = list(GOOGLE_SEARCH_TOOL)
        elif function_tool:
            config["tools"] = [function_tool]

        if prompt.thinking_level is not None:
            config["thinking_config"] = types.ThinkingConfig.model_validate({"thinking_level": prompt.thinking_level})
        elif prompt.thinking_budget is not None:
            if _uses_thinking_level_model(model):
                config["thinking_config"] = types.ThinkingConfig.model_validate(
                    {"thinking_level": "LOW"}
                )
            else:
                config["thinking_config"] = types.ThinkingConfig(
                    thinking_budget=prompt.thinking_budget
                )

        output_type = prompt.output_format.get("type") if prompt.output_format else None
        if output_type == "JSON":
            config["response_mime_type"] = "application/json"
            if prompt.response_schema:
                config["response_schema"] = prompt.response_schema

        config.update(overrides)
        return types.GenerateContentConfig.model_validate(config)

    @staticmethod
    def _model_for_prompt(prompt: Prompt, settings: RuntimeAISettings | None = None) -> str:
        """Choose the configured text model for a prompt's requested tier."""
        settings = settings or runtime_ai_settings()
        if prompt.model_tier == "utility":
            return settings["AI_UTILITY_MODEL"]
        return settings["AI_MODEL"]

    def _build_contents(self, prompt: Prompt) -> list[types.ContentUnionDict]:
        contents: list[types.ContentUnionDict] = [prompt.build()]
        for data in prompt.bytes:
            contents.append(
                types.Part.from_bytes(data=data["bytes"], mime_type=data["mime_type"])
            )
        for file in prompt.files:
            if ref := file.get("report_file_ref"):
                contents.append(types.Part.from_text(text=f"Original for report_file_ref {ref}:"))
            elif label := file.get("file_label"):
                contents.append(types.Part.from_text(text=f"Original for {label}:"))
            contents.append(
                types.Part.from_uri(file_uri=file["uri"], mime_type=file["mime_type"])
            )
        return contents

    def count_file_tokens(self, files: list[FilePart], *, model_tier: str = "primary") -> int | None:
        """Count an upload bundle against the configured primary or utility model."""
        control = current_execution_control()
        options = retry_http_options(attempts=1)
        # A routing decision must leave time for the actual planning request.
        options.timeout = 5000
        if control is not None:
            options.timeout = min(options.timeout, max(1, int(control.remaining_seconds * 1000)))
        settings = runtime_ai_settings()
        model = settings["AI_UTILITY_MODEL"] if model_tier == "utility" else settings["AI_MODEL"]
        result = self.client.models.count_tokens(
            model=model,
            contents=[
                types.Part.from_uri(file_uri=file["uri"], mime_type=file["mime_type"])
                for file in files
            ],
            config=types.CountTokensConfig(http_options=options),
        )
        return result.total_tokens

    @staticmethod
    def _extract_text(response: types.GenerateContentResponse, output_format: str | None):
        if response.candidates:
            candidate = response.candidates[0]

            finish = _finish_reason_name(
                getattr(candidate, "finish_reason", None)
            )
            if finish in BLOCKED_FINISH_REASONS:
                raise exceptions.AIException(
                    f"Content generation blocked. Reason: {finish}"
                )

            if candidate.content and candidate.content.parts:
                text_parts = [
                    p.text
                    for p in candidate.content.parts
                    if hasattr(p, "text") and p.text and not getattr(p, "thought", None)
                ]
                if text_parts:
                    result = GenAI.cleanup("\n".join(text_parts), output_format)
                    if output_format == "JSON" or result:
                        return result

            if finish and finish not in EMPTY_FINISH_REASONS:
                raise exceptions.AIException(
                    f"Content generation ended without text. Reason: {finish}"
                )

        return None

    @overload
    def generate_content[T](self, prompt: Prompt, *, validator: Callable[[object], T], validation_retries: int = 0) -> T: ...
    @overload
    def generate_content(self, prompt: Prompt, *, validator: None = None, validation_retries: int = 0) -> ModelValue: ...


    def generate_content[T](self, prompt: Prompt, *, validator: Callable[[object], T] | None = None, validation_retries: int = 0) -> T | ModelValue:
        """Generate and optionally validate text under one observable call boundary."""
        if not CONFIG.AI_ENABLED:
            raise exceptions.AIException("AI is disabled for this installation.")
        observer = GenerationObserver(prompt)
        token = observer.install()
        terminal_error = None
        control = current_execution_control()
        session = ProviderSession(control) if control is not None and (
            getattr(control, "report_planning", False)
            or getattr(control, "cancellable_provider", False)
        ) else None
        session_token = current_session.set(session)
        try:
            settings = runtime_ai_settings()
            model = GenAI._model_for_prompt(prompt, settings=settings)
            observer.resolution(model=model, location=settings.get("AI_LOCATION"))
            for attempt in range(EMPTY_TEXT_RETRY_ATTEMPTS):
                try:
                    if validation_retries:
                        result = self._generate_content_once(
                            prompt, model=model, validator=validator,
                            validation_retries=validation_retries,
                        )
                    else:
                        result = self._generate_content_once(prompt, model=model)
                    if not validation_retries:
                        observer.provider_result(result)
                    if validator is not None and not validation_retries:
                        execution_control = current_execution_control()
                        if execution_control is not None:
                            execution_control.set_phase("validating", check_deadline=False)
                        observer.begin_validation(result)
                        validated = validator(result)
                        observer.validated_result(validated)
                        result = validated
                    return result
                except exceptions.AIException as error:
                    if (
                        str(error) != EMPTY_TEXT_RESPONSE_MESSAGE
                        or validation_retries
                        or attempt + 1 >= EMPTY_TEXT_RETRY_ATTEMPTS
                    ):
                        raise
                    observer.empty_retry()
                    ai_debug(
                        "ai.generate.empty_text_retry",
                        prompt_type=getattr(prompt, "prompt_type", None),
                        attempt=attempt + 2,
                        max_attempts=EMPTY_TEXT_RETRY_ATTEMPTS,
                    )

            raise exceptions.AIException(EMPTY_TEXT_RESPONSE_MESSAGE)
        except BaseException as error:
            terminal_error = error.__cause__ if isinstance(error, ReportOriginalsRejected) else error
            raise
        finally:
            current_session.reset(session_token)
            try:
                if session is not None:
                    session.close()
            finally:
                observer.finish(error=terminal_error)
                observer.reset(token)
                observer.persist()

    def _request_content(self, **kwargs: Unpack[ContentRequest]) -> types.GenerateContentResponse:
        session = current_session.get()
        if session is not None:
            return session.request(**kwargs)
        return self.client.models.generate_content(**kwargs)

    def _request_text(self, stage: str, **kwargs: Unpack[ContentRequest]) -> types.GenerateContentResponse:
        observer = current_observer()
        if observer is not None:
            observer.start_round(stage)
        control = current_execution_control()
        if control is not None:
            control.before_provider(stage)
        if observer is not None:
            observer.request(stage)
        with generation_timing("provider"):
            return self._request_content(**kwargs)

    def _generate_content_once(self, prompt: Prompt, model: str, validator=None, validation_retries: int = 0):
        """Generate text content from a Prompt, including optional tool-call loops."""
        contents = self._build_contents(prompt)
        assert prompt.output_format is not None
        output_format = prompt.output_format.get("type")
        if validator is not None and prompt.response_schema:
            # Keep the contract visible when provider-side schema constraints are
            # disabled. Dynamic form values must survive local validation intact.
            contents.append(types.Content(role="user", parts=[types.Part.from_text(
                text="Return the complete proposal using this JSON schema:\n"
                + json.dumps(prompt.response_schema)
            )]))
        config = GenAI.create_config(prompt, model=model)
        final_config = None
        if (prompt.tools or prompt.search) and output_format == "JSON":
            # Search/tool turns can return empty candidates when combined with
            # provider-side JSON constraints. The prompt still requires JSON,
            # and cleanup validates it; schema-bearing tool flows get a separate
            # constrained final pass below.
            config = GenAI.create_config(
                prompt,
                model=model,
                response_mime_type=None,
                response_schema=None,
            )
            if prompt.response_schema and validator is None:
                final_config = GenAI.create_config(
                    prompt,
                    model=model,
                    tools=list(GOOGLE_SEARCH_TOOL) if prompt.search else None,
                )
        observer = current_observer()
        execution_control = current_execution_control()
        try:
            response = self._request_text(
                "initial", model=model, contents=contents, config=config
            )
        except Exception as e:
            if execution_control is not None:
                execution_control.ensure_active()
            if observer is not None:
                observer.provider_error(
                    e,
                    "initial",
                    quota=is_provider_quota_error(e),
                )
            if (
                prompt.files
                and (
                    prompt.prompt_type == "ai report"
                    or (prompt.prompt_type == "file summary" and len(prompt.files) > 1)
                )
                and ReportOriginalsRejected.matches(e)
            ):
                raise ReportOriginalsRejected(provider_error_message(e)) from e
            _raise_provider_error(e)
        if observer is not None:
            observer.response(response)
        if execution_control is not None:
            execution_control.after_provider(
                "initial",
                check_deadline=bool(prompt.tools and response.function_calls),
            )
        self._log_response(response, "initial")

        if validator is None and (not prompt.tools or not response.function_calls):
            if final_config:
                return self._generate_structured_final(
                    contents,
                    final_config,
                    prompt,
                    output_format,
                    source_response=response,
                    model=model,
                )
            text = GenAI._extract_text(response, output_format)
            if text is not None:
                return text
            raise exceptions.AIException(EMPTY_TEXT_RESPONSE_MESSAGE)

        return self._tool_loop(
            response,
            contents,
            config,
            prompt,
            output_format,
            final_config=final_config,
            model=model,
            validator=validator,
            validation_retries=validation_retries,
        )

    @staticmethod
    def _log_response(response, label=""):
        usage = getattr(response, "usage_metadata", None)
        if usage and debug_enabled():
            ai_debug(
                "ai.response.usage",
                label=label,
                prompt_tokens=getattr(usage, "prompt_token_count", None),
                cached_content_tokens=getattr(
                    usage,
                    "cached_content_token_count",
                    None,
                ),
                output_tokens=getattr(usage, "candidates_token_count", None),
                thought_tokens=getattr(usage, "thoughts_token_count", None),
                total_tokens=getattr(usage, "total_token_count", None),
                traffic_type=getattr(usage, "traffic_type", None),
            )

        candidate = response.candidates[0] if response.candidates else None
        if not candidate:
            return

        grounding = getattr(candidate, "grounding_metadata", None)
        if grounding:
            queries = getattr(grounding, "web_search_queries", None)
            if queries and debug_enabled():
                debug_log(f"[ai:{label}] Google Search queries: {queries}")

        if candidate.content and candidate.content.parts and debug_enabled():
            for part in candidate.content.parts:
                if hasattr(part, "text") and part.text:
                    preview = part.text[:200].replace("\n", " ")
                    debug_log(f"[ai:{label}] Model text: {preview}...")

    def _tool_loop(
        self,
        response: types.GenerateContentResponse,
        contents: list[types.ContentUnionDict],
        config: types.GenerateContentConfig,
        prompt: Prompt,
        output_format: str | None,
        final_config=None,
        model=None,
        validator=None,
        validation_retries=0,
    ):
        context: dict[str, object]
        max_iterations = prompt.max_tool_iterations or MAX_TOOL_ITERATIONS
        model = model or GenAI._model_for_prompt(prompt)
        from .report_payloads import ReportToolPayloads

        report_payloads = ReportToolPayloads() if getattr(prompt, "prompt_type", None) == "ai report" else None
        tool_cache = {}
        tool_trace = []
        validation_attempts = 0
        retrieval_finished = False
        thinking_escalated = prompt.thinking_level != "LOW"

        def _escalate_thinking() -> None:
            nonlocal config, final_config, thinking_escalated
            if thinking_escalated:
                return
            thinking_escalated = True
            config = config.model_copy(deep=True)
            config.thinking_config = None
            if final_config is not None:
                final_config = final_config.model_copy(deep=True)
                final_config.thinking_config = None

        while True:
            observer = current_observer()
            execution_control = current_execution_control()
            iteration = len(tool_trace)
            provider_stage = "tool"
            if not response.function_calls:
                if final_config:
                    return self._generate_structured_final(
                        contents, final_config, prompt, output_format,
                        source_response=response, tool_trace=tool_trace, model=model,
                    )
                try:
                    result = GenAI._extract_text(response, output_format)
                    if result is None:
                        raise exceptions.AIException(EMPTY_TEXT_RESPONSE_MESSAGE)
                    if validator is not None:
                        if execution_control is not None:
                            execution_control.set_phase("validating", check_deadline=False)
                        if observer is not None:
                            observer.provider_result(result)
                            observer.begin_validation(result)
                        result = validator(result)
                        if observer is not None:
                            observer.validated_result(result)
                    return result
                except exceptions.AIException as error:
                    if validator is None or validation_attempts >= validation_retries:
                        raise
                    validation_attempts += 1
                    mark_outcome("model_repair")
                    ai_debug(
                        "ai.generate.validation_failed", error=str(error),
                        attempt=validation_attempts, max_attempts=validation_retries,
                    )
                    if response.candidates and response.candidates[0].content:
                        contents.append(response.candidates[0].content)
                    tool_guidance = (
                        ""
                        if retrieval_finished
                        else "You may read tools for missing information. "
                    )
                    contents.append(types.Content(role="user", parts=[
                        types.Part.from_text(text=(
                            f"Response validation failed: {error}\n"
                            "Correct the executable data using the evidence, exact "
                            "references and schemas already in this conversation. "
                            f"{tool_guidance}Return the "
                            "complete corrected JSON response, preserving all requested "
                            "outcomes and valid values. Follow the original output "
                            "contract and make any summary match the final content. "
                            "Do not turn a formatting or validation error into a "
                            "question for the user or a needs_review action."
                        )),
                    ]))
                    provider_stage = "validation_repair"
                    _escalate_thinking()
            else:
                if retrieval_finished:
                    raise exceptions.AIException(
                        "The model requested more retrieval after the planning budget ended. Retry generation."
                    )
                if iteration >= max_iterations:
                    break
                iteration_trace = {
                    "iteration": iteration + 1,
                    "requested_calls": summarize_function_calls(response.function_calls),
                    "calls": [],
                }
                tool_trace.append(iteration_trace)

                if debug_enabled():
                    debug_log(f"[ai:tool-loop] Iteration {iteration + 1}/{max_iterations}")
                assert response.candidates and response.candidates[0].content
                contents.append(response.candidates[0].content)

                try:
                    observer = current_observer()
                    with generation_timing("tool"):
                        tool_responses, file_parts = execute_function_calls(
                            response.function_calls,
                            cast("User", prompt.user),
                            cache=tool_cache,
                            report_payloads=report_payloads,
                            debug=debug_enabled(),
                            trace=iteration_trace["calls"],
                            max_file_parts=prompt.max_tool_file_parts_per_turn,
                            max_image_previews=prompt.max_tool_image_previews_per_turn,
                            execution_control=execution_control,
                            staged_url_images=getattr(prompt, "staged_url_images", None),
                        )
                except Exception as e:
                    execution_control = current_execution_control()
                    if execution_control is not None:
                        execution_control.ensure_active()
                    if observer is not None:
                        observer.tool_round(
                            response.function_calls,
                            iteration_trace["calls"],
                        )
                    context = _tool_loop_context(
                        prompt,
                        tool_trace,
                        max_iterations=max_iterations,
                        failed_iteration=iteration + 1,
                    )
                    exceptions.capture(e, context=context)
                    raise exceptions.AIException(
                        f"Error executing function calls: {e}",
                        context=context,
                    ) from e

                if observer is not None:
                    observer.tool_round(
                        response.function_calls,
                        iteration_trace["calls"],
                    )

                turn_parts: list[types.Part] = list(tool_responses)

                if (
                    getattr(prompt, "prompt_type", None) == "ai report"
                    and _function_calls_require_thinking_escalation(
                        response.function_calls
                    )
                ):
                    _escalate_thinking()

                if file_parts:
                    for media in file_parts:
                        raw_bytes = media.get("bytes")
                        if isinstance(raw_bytes, bytes):
                            if ref := media.get("report_file_ref"):
                                turn_parts.append(
                                    types.Part.from_text(
                                        text=f"Fetched image preview for {ref}:"
                                    )
                                )
                            elif label := media.get("file_label"):
                                turn_parts.append(
                                    types.Part.from_text(text=f"{label}:")
                                )
                            turn_parts.append(
                                types.Part.from_bytes(
                                    data=raw_bytes,
                                    mime_type=media["mime_type"],
                                )
                            )
                        else:
                            uri = media.get("uri")
                            if isinstance(uri, str):
                                if label := media.get("file_label"):
                                    turn_parts.append(
                                        types.Part.from_text(text=f"{label}:")
                                    )
                                turn_parts.append(
                                    types.Part.from_uri(
                                        file_uri=uri,
                                        mime_type=media["mime_type"],
                                    )
                                )

                # Gemini API only accepts "user" and "model" content roles;
                # function responses and follow-up fetched media share one user turn.
                contents.append(types.Content(role="user", parts=turn_parts))

            if (
                not retrieval_finished
                and execution_control is not None
                and getattr(execution_control, "report_planning", False)
                and (
                    len(tool_trace) >= min(16, max_iterations)
                    or execution_control.remaining_seconds <= 180
                )
            ):
                retrieval_finished = True
                config = (final_config or config).model_copy(deep=True)
                final_config = None
                config.tools = None
                config.tool_config = None
                finish_part = types.Part.from_text(text=(
                    "Retrieval is finished. Return the complete final output now "
                    "using the evidence already collected. Do not request tools. "
                    "Clearly identify unsupported changes instead of searching again."
                ))
                last_content = contents[-1] if contents else None
                if (
                    isinstance(last_content, types.Content)
                    and last_content.role == "user"
                    and last_content.parts is not None
                ):
                    last_content.parts.append(finish_part)
                else:
                    contents.append(types.Content(role="user", parts=[finish_part]))
                provider_stage = "structured_final"

            try:
                execution_control = current_execution_control()
                response = self._request_text(
                    provider_stage, model=model, contents=contents, config=config
                )
            except Exception as e:
                if execution_control is not None:
                    execution_control.ensure_active()
                context = _tool_loop_context(
                    prompt,
                    tool_trace,
                    max_iterations=max_iterations,
                    failed_iteration=iteration + 1,
                )
                if observer is not None:
                    observer.provider_error(
                        e,
                        provider_stage,
                        quota=is_provider_quota_error(e),
                    )
                _raise_provider_error(e, extra_context=context)
            if observer is not None:
                observer.response(response)
            if execution_control is not None:
                execution_control.after_provider(
                    provider_stage,
                    check_deadline=bool(response.function_calls),
                )
            self._log_response(response, "tool-loop")

        context = _tool_loop_context(
            prompt,
            tool_trace,
            max_iterations=max_iterations,
            completed_iterations=len(tool_trace),
            pending_calls=summarize_function_calls(response.function_calls or []),
        )
        raise exceptions.AIException(
            f"AI tool limit ({max_iterations} rounds) reached; the model still "
            "requested tools. Try again with less context or a simpler form.",
            context=context,
        )

    def _generate_structured_final(
        self,
        contents,
        config,
        prompt,
        output_format,
        source_response=None,
        tool_trace=None,
        model=None,
    ):
        model = model or GenAI._model_for_prompt(prompt)
        final_contents = [*contents]
        if source_response and getattr(source_response, "candidates", None):
            source_content = getattr(source_response.candidates[0], "content", None)
            if source_content is not None:
                final_contents.append(source_content)
        final_contents.append(
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            "Return the final JSON response now using the output "
                            "format. Do not request tools."
                        )
                    )
                ],
            )
        )
        observer = current_observer()
        execution_control = current_execution_control()
        try:
            response = self._request_text(
                "structured_final",
                model=model,
                contents=final_contents,
                config=config,
            )
        except Exception as e:
            if execution_control is not None:
                execution_control.ensure_active()
            if observer is not None:
                observer.provider_error(
                    e,
                    "structured_final",
                    quota=is_provider_quota_error(e),
                )
            _raise_provider_error(
                e,
                extra_context=(
                    _tool_loop_context(prompt, tool_trace, final_response=True)
                    if tool_trace
                    else None
                ),
            )
        if execution_control is not None:
            execution_control.after_provider("structured_final")
        if observer is not None:
            observer.response(response)
        self._log_response(response, "structured-final")

        text = GenAI._extract_text(response, output_format)
        if text is not None:
            return text
        raise exceptions.AIException(EMPTY_TEXT_RESPONSE_MESSAGE)

    def generate_image(self, prompt: Prompt, aspect_ratio: str | None = None) -> GeneratedImage:
        """Generate an image from a Prompt and return a BytesIO buffer."""
        if not CONFIG.AI_ENABLED:
            raise exceptions.AIException("AI is disabled for this installation.")
        model = runtime_ai_settings()["AI_IMAGE_MODEL"]
        if _is_imagen_model(model):
            return self._generate_imagen_image(prompt, model, aspect_ratio=aspect_ratio)

        contents = self._build_contents(prompt)
        overrides: dict[str, object] = {"response_modalities": IMAGE_RESPONSE_MODALITIES}
        if aspect_ratio:
            overrides["image_config"] = types.ImageConfig(aspect_ratio=aspect_ratio)
        config = GenAI.create_config(prompt, model=model, **overrides)

        response = _run_image_request(
            lambda: self._request_content(
                model=model, contents=contents, config=config
            )
        )

        if not response.candidates:
            raise exceptions.AIException("No image generated in response")

        candidate = response.candidates[0]
        finish = _finish_reason_name(getattr(candidate, "finish_reason", None))
        if finish in BLOCKED_FINISH_REASONS:
            raise exceptions.AIException(f"Image generation blocked: {finish}")

        if candidate.content and candidate.content.parts:
            for part in candidate.content.parts:
                if part.inline_data and part.inline_data.data:
                    return _make_generated_image(
                        part.inline_data.data, part.inline_data.mime_type
                    )

        raise exceptions.AIException("No image data in response")

    def _generate_imagen_image(self, prompt: Prompt, model: str, aspect_ratio: str | None = None) -> GeneratedImage:
        """Generate an image through Imagen's generate_images endpoint."""
        config = types.GenerateImagesConfig(number_of_images=1)
        if aspect_ratio:
            config.aspect_ratio = aspect_ratio

        response = _run_image_request(
            lambda: self.client.models.generate_images(
                model=model,
                prompt=_image_prompt_text(prompt),
                config=config,
            )
        )

        for generated in response.generated_images or []:
            image = getattr(generated, "image", None)
            if image and image.image_bytes:
                return _make_generated_image(image.image_bytes, image.mime_type)

        filtered = next(
            (
                generated.rai_filtered_reason
                for generated in response.generated_images or []
                if getattr(generated, "rai_filtered_reason", None)
            ),
            None,
        )
        if filtered:
            raise exceptions.AIException(f"Image generation blocked: {filtered}")

        raise exceptions.AIException("No image data in response")


class GeneratedImage(BytesIO):
    """Image data and the corresponding MIME type returned by the provider."""

    content_type: str


ai_model = GenAI()
