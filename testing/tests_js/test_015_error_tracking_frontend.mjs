import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import {
	captureError,
	captureNetworkError,
	configureSentry,
	isTransientNetworkError,
} from "../../src/script/shared/errors.ts";
import { createBrowser } from "../utility/js/environment.mjs";

function setupErrorTracking(
	t,
	{
		dsn = "https://public-key@errors.example.test/42",
		initialized = true,
	} = {},
) {
	const meta = dsn ? `<meta name="sentry-dsn" content="${dsn}">` : "";
	createBrowser(t, {
		html: `<!doctype html><head>${meta}</head><body></body>`,
	});
	t.mock.method(console, "error", () => {});
	const captured = [];
	const inits = [];
	const options = {};
	const processors = [];
	window.Sentry = {
		addEventProcessor: (processor) => processors.push(processor),
		captureException: (...args) => captured.push(args),
		captureMessage: (...args) => captured.push(args),
		getClient: () =>
			initialized
				? {
						getOptions: () => options,
					}
				: null,
		init: (sentryOptions) => inits.push(sentryOptions),
	};
	return { captured, dsn, inits, options, processors };
}

test("test_login_error_delegates_to_shared_capture", async (t) => {
	createBrowser(t);
	const navigatorObject = navigator;
	const descriptor = Object.getOwnPropertyDescriptor(
		navigatorObject,
		"userAgent",
	);
	Object.defineProperty(navigatorObject, "userAgent", {
		configurable: true,
		value: "Lagniappe Test Browser",
	});
	t.after(() => {
		if (descriptor) {
			Object.defineProperty(navigatorObject, "userAgent", descriptor);
		} else {
			delete navigatorObject.userAgent;
		}
	});
	const calls = [];
	const captureErrorBoundary = t.mock.fn((...args) => calls.push(args));
	const { captureLoginError } = await esmock.strict(
		"../../src/script/login/error.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError: captureErrorBoundary,
			},
		},
	);
	const error = new Error("login failed");

	captureLoginError(error, "reset_password");

	assert.equal(calls.length, 1);
	assert.equal(calls[0][0], error);
	assert.equal(calls[0][1], null);
	assert.equal(calls[0][2].login.operation, "reset_password");
	assert.equal(calls[0][2].login.userAgent, "Lagniappe Test Browser");
	assert.ok(calls[0][2].login.timestamp);
});

test("test_capture_error_normalizes_sentry_context_values", (t) => {
	const { captured } = setupErrorTracking(t);
	captureError(new Error("boom"), null, {
		type: "unhandledrejection",
		route: "/widgets/example",
		event: { type: "unhandledrejection" },
		flags: ["alpha", "beta"],
		missing: undefined,
		skip: () => {},
		marker: Symbol("skip"),
	});

	const contexts = captured[0]?.[1]?.contexts;
	assert.ok(contexts);
	for (const [key, value] of Object.entries(contexts)) {
		assert.equal(
			Boolean(value && typeof value === "object" && !Array.isArray(value)),
			true,
			`Context ${key} was not normalized to an object`,
		);
	}
	assert.equal(contexts.type.value, "unhandledrejection");
	assert.equal(contexts.route.value, "/widgets/example");
	assert.equal(contexts.event.type, "unhandledrejection");
	assert.deepEqual(contexts.flags.values, ["alpha", "beta"]);
	for (const omitted of ["missing", "skip", "marker"]) {
		assert.equal(omitted in contexts, false);
	}
});

test("test_configure_sentry_drops_malformed_blocking_operation_warning", (t) => {
	const { processors } = setupErrorTracking(t);
	configureSentry();
	assert.equal(processors.length, 1);
	const result = processors[0]({
		type: "generic",
		level: "warning",
		transaction: "internal.notifications",
		culprit: "internal.notifications",
		metadata: { title: "Blocking Operation" },
		contexts: {
			trace: {
				trace_id: "2ef4092f9ce74f18b84c868c5a569581",
				span_id: null,
				status: "unknown",
				type: "trace",
			},
		},
	});
	assert.equal(result, null);
});

test("test_configure_sentry_removes_invalid_trace_context_without_dropping_event", (t) => {
	const { processors } = setupErrorTracking(t);
	configureSentry();
	const result = processors[0]({
		type: "generic",
		level: "info",
		contexts: {
			browser: { name: "Chrome" },
			trace: {
				trace_id: "2ef4092f9ce74f18b84c868c5a569581",
				span_id: null,
			},
		},
	});
	assert.notEqual(result, null);
	assert.equal("trace" in result.contexts, false);
	assert.equal(result.contexts.browser.name, "Chrome");
});

test("test_configure_sentry_filters_notification_long_task_spans_and_uses_stream_options", (t) => {
	const { options, processors } = setupErrorTracking(t);
	configureSentry();
	assert.equal(options.beforeSendTransaction, undefined);
	assert.ok(Array.isArray(options.ignoreSpans));
	assert.ok(
		options.ignoreSpans.some((rule) => rule.op === "ui.long-task") &&
			options.ignoreSpans.some((rule) => rule.op === "ui.long-animation-frame"),
	);

	// Streamed span sanitizer redacts sensitive attributes while keeping safe metadata.
	const sanitizedSpan = options.beforeSendSpan({
		trace_id: "2ef4092f9ce74f18b84c868c5a569581",
		span_id: "abcdef1234567890",
		name: "POST /items?password=span-secret",
		start_timestamp: 1,
		status: "ok",
		is_segment: false,
		attributes: {
			"sentry.op": "http.client",
			"http.response.status_code": 200,
			prompt: "prompt-secret",
			authorization: "Bearer auth-secret",
			omitted: undefined,
		},
	});
	assert.equal(sanitizedSpan.attributes["sentry.op"], "http.client");
	assert.equal(sanitizedSpan.attributes["http.response.status_code"], 200);
	assert.equal(sanitizedSpan.attributes.prompt, "[REDACTED]");
	assert.equal(sanitizedSpan.attributes.authorization, "[REDACTED]");
	assert.equal("omitted" in sanitizedSpan.attributes, false);
	assert.equal(sanitizedSpan.name.includes("span-secret"), false);

	// Event processor still strips notification blocking spans on legacy transaction events.
	const result = processors[0]({
		type: "transaction",
		transaction: "internal.notifications",
		spans: [
			{ op: "ui.long-task", description: "Main UI thread blocked" },
			{
				op: "ui.long-animation-frame",
				description: "Main UI thread blocked",
			},
			{ op: "http.client", description: "GET /l/notifications" },
		],
	});
	assert.equal(result.spans.length, 1);
	assert.equal(result.spans[0].op, "http.client");
});

test("test_configure_sentry_redacts_browser_request_and_context_payloads", (t) => {
	const { processors } = setupErrorTracking(t);
	configureSentry();
	const result = processors[0]({
		request: {
			url: "https://example.test/items/private-id?token=query-secret",
			method: "POST",
			query_string: "token=query-secret",
			data: { document: "request-body-secret" },
			cookies: { session: "cookie-secret" },
			headers: {
				Accept: "application/json",
				Authorization: "Bearer authorization-secret",
				"User-Agent": "Lagniappe Privacy Test",
				"X-Api-Key": "header-secret",
			},
		},
		user: { email: "private@example.test" },
		contexts: {
			auth: {
				password: "context-secret",
				email: "nested-email-secret@example.test",
				refreshTokens: ["plural-token-secret"],
				input_tokens: 42,
				detail: 'password="quoted secret value"',
			},
		},
		exception: {
			values: [
				{
					value: "failed with password=exception-secret",
					stacktrace: {
						frames: [
							{ filename: "example.mjs", vars: { secret: "frame-secret" } },
						],
					},
				},
			],
		},
		spans: [
			{
				description: "provider request",
				data: {
					prompt: "prompt-secret",
					"http.response.status_code": 500,
				},
			},
		],
	});
	const serialized = JSON.stringify(result);
	for (const secret of [
		"private-id",
		"query-secret",
		"request-body-secret",
		"cookie-secret",
		"authorization-secret",
		"header-secret",
		"private@example.test",
		"context-secret",
		"nested-email-secret@example.test",
		"plural-token-secret",
		"quoted secret value",
		"exception-secret",
		"frame-secret",
		"prompt-secret",
	]) {
		assert.equal(
			serialized.includes(secret),
			false,
			`Sensitive value remained: ${secret}`,
		);
	}
	assert.deepEqual(result.request, {
		method: "POST",
		headers: {
			Accept: "application/json",
			"User-Agent": "Lagniappe Privacy Test",
		},
	});
	assert.equal("user" in result, false);
	assert.equal(result.contexts.auth.password, "[REDACTED]");
	assert.equal(result.contexts.auth.refreshTokens, "[REDACTED]");
	assert.equal(result.contexts.auth.input_tokens, 42);
	assert.equal(result.spans[0].data.prompt, "[REDACTED]");
	assert.equal(result.spans[0].data["http.response.status_code"], 500);
});

test("test_configure_sentry_drops_malformed_breadcrumb_container", (t) => {
	const { processors } = setupErrorTracking(t);
	configureSentry();
	const result = processors[0]({
		message: "malformed breadcrumb event",
		breadcrumbs: { unexpected: "object instead of array" },
	});
	assert.equal("breadcrumbs" in result, false);
});

test("test_configure_sentry_uses_installation_dsn_without_default_pii", (t) => {
	const { dsn, inits } = setupErrorTracking(t, { initialized: false });
	configureSentry();
	assert.equal(inits.length, 1);
	assert.equal(inits[0].dsn, dsn);
	assert.equal(inits[0].sendDefaultPii, false);
	assert.equal(inits[0].beforeSendTransaction, undefined);
	assert.equal(typeof inits[0].beforeSendSpan, "function");
	assert.ok(Array.isArray(inits[0].ignoreSpans));
});

test("test_configure_sentry_does_not_initialize_without_dsn", (t) => {
	const { inits, processors } = setupErrorTracking(t, {
		dsn: null,
		initialized: false,
	});
	configureSentry();
	assert.equal(inits.length, 0);
	assert.equal(processors.length, 0);
});

test("test_capture_network_error_suppresses_transient_fetch_and_sw_errors", (t) => {
	const { captured } = setupErrorTracking(t);
	const transientErrors = [
		new TypeError("Failed to fetch"),
		new TypeError("Failed to fetch (example.test)"),
		new TypeError("Load failed"),
		new TypeError("Load failed (example.test)"),
		new TypeError("NetworkError when attempting to fetch resource."),
		new TypeError(
			"Failed to register a ServiceWorker for scope ('https://example.test/') with script ('https://example.test/sw.js'): An unknown error occurred when fetching the script.",
		),
		Object.assign(new Error("Request aborted"), { name: "AbortError" }),
	];

	for (const error of transientErrors) {
		assert.equal(
			isTransientNetworkError(error),
			true,
			`Expected transient network error to be suppressed: ${error.message}`,
		);
		captureNetworkError(error, "https://example.test/internal/poll");
	}
	assert.equal(captured.length, 0);

	const realTypeError = new TypeError("Cannot read properties of undefined");
	assert.equal(isTransientNetworkError(realTypeError), false);
	captureNetworkError(realTypeError, "https://example.test/internal/poll");
	assert.equal(captured.length, 1);

	captureNetworkError(
		transientErrors[1],
		"https://example.test/internal/poll",
		{
			forceReport: true,
		},
	);
	assert.equal(captured.length, 2);
});
