import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser, mockFetch } from "../utility/js/environment.mjs";

test("test_login_action_button_uses_fixed_icon_and_text_slots", async (t) => {
	createBrowser(t, {
		html: `
			<button data-role="signin">
				<span data-role="icon" data-visible="false"></span>
				<span data-role="text">Continue</span>
			</button>
		`,
	});
	const { setLoginActionButton } = await import(
		"../../src/script/login/forms.ts"
	);
	const button = document.querySelector("[data-role='signin']");
	const iconSlot = button.querySelector("[data-role='icon']");
	const textSlot = button.querySelector("[data-role='text']");

	setLoginActionButton(button, "Checking Email", "spinner");
	assert.equal(
		button.children[0],
		iconSlot,
		"Login button replaced its fixed icon slot",
	);
	assert.equal(
		button.children[1],
		textSlot,
		"Login button replaced its fixed text slot",
	);
	assert.equal(iconSlot.dataset.visible, "true");
	assert.equal(
		iconSlot.firstElementChild?.dataset.icon,
		"spinner",
		"Login button did not render its spinner in the icon slot",
	);
	assert.equal(
		textSlot.textContent,
		"Checking Email",
		"Login button did not update its text slot",
	);

	setLoginActionButton(button, "Continue");
	assert.equal(
		iconSlot.dataset.visible,
		"false",
		"Login button did not hide its icon slot",
	);
	assert.equal(
		iconSlot.children.length,
		0,
		"Login button did not clear its icon slot",
	);
	assert.equal(
		textSlot.textContent,
		"Continue",
		"Login button did not restore its text slot",
	);

	const unstructuredButton = document.createElement("button");
	setLoginActionButton(unstructuredButton, "Sign In", "spinner");
	assert.equal(
		unstructuredButton.children[0]?.dataset.role,
		"icon",
		"Login helper did not create an icon slot",
	);
	assert.equal(
		unstructuredButton.children[1]?.dataset.role,
		"text",
		"Login helper did not create a text slot",
	);

	const { setActionButtonSlots } = await import(
		"../../src/script/shared/icons.ts"
	);
	assert.equal(
		setLoginActionButton,
		setActionButtonSlots,
		"setLoginActionButton should delegate directly to shared setActionButtonSlots",
	);
	setActionButtonSlots(null, "Ignored", "spinner");
});

test("test_owner_setup_supports_password_only_mode", async (t) => {
	createBrowser(t, {
		html: `
			<form data-role="owner-setup" class="hidden">
				<p data-role="error" class="hidden"></p>
				<p data-role="success" class="hidden"></p>
				<section data-role="owner-google-setup" class="hidden">
					<p data-role="error" class="hidden"></p>
				</section>
				<section data-role="owner-password-setup">
					<p data-role="error" class="hidden"></p>
					<input type="password">
				</section>
				<button data-role="signin" type="button">
					<span data-role="text">Create Password</span>
				</button>
			</form>
		`,
	});
	const { OwnerSetupForm } = await import("../../src/script/login/forms.ts");
	const form = document.querySelector("[data-role='owner-setup']");
	const passwordSetup = form.querySelector(
		"[data-role='owner-password-setup']",
	);
	const passwordError = passwordSetup.querySelector("[data-role='error']");
	const ownerSetup = new OwnerSetupForm({}, form);
	ownerSetup.data = {
		email: "owner@example.test",
		error: "Provider unavailable",
	};
	ownerSetup.show();

	assert.equal(
		ownerSetup.error,
		passwordError,
		"Password-only owner setup did not select its visible error slot",
	);
	assert.equal(
		passwordSetup.classList.contains("hidden"),
		false,
		"Password-only owner setup hid its available setup pane",
	);
	assert.equal(
		form.classList.contains("hidden"),
		false,
		"Password-only owner setup did not open",
	);
	assert.equal(
		passwordError.textContent,
		"Provider unavailable",
		"Password-only owner setup did not display its error safely",
	);
});

test("test_login_forms_focus_initial_input_after_unhiding", async (t) => {
	createBrowser(t, {
		html: `
			<div id="emailCheck" class="hidden">
				<div data-role="error" class="hidden"></div>
				<input type="email" />
				<button data-role="signin"><span data-role="text">Continue</span></button>
				<button data-role="back-to-method">Back</button>
			</div>
			<div id="signIn" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<div data-hide-on-confirmation>
					<input type="password" />
					<button data-role="signin"><span data-role="text">Sign In</span></button>
					<button data-role="show-forgot-form">Forgot?</button>
				</div>
				<button data-role="back-to-email">Use different email</button>
			</div>
			<div id="forgotPassword" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<input type="email" />
				<button data-role="reset-password-email"><span data-role="text">Send Reset Email</span></button>
				<button data-role="back-to-signin">Back</button>
			</div>
		`,
	});
	const { EmailCheckForm, SignInForm, ForgotPasswordForm } = await import(
		"../../src/script/login/forms.ts"
	);

	const spyFocusOrder = (container, input) => {
		let hiddenWhenFocused = null;
		const origFocus = input.focus.bind(input);
		input.focus = (...args) => {
			hiddenWhenFocused = container.classList.contains("hidden");
			return origFocus(...args);
		};
		return () => hiddenWhenFocused;
	};

	const emailCheckElt = document.getElementById("emailCheck");
	const emailCheckInput = emailCheckElt.querySelector("input[type='email']");
	const getEmailCheckHidden = spyFocusOrder(emailCheckElt, emailCheckInput);
	const emailCheck = new EmailCheckForm({}, emailCheckElt);
	emailCheck.show();
	assert.equal(getEmailCheckHidden(), false);
	assert.equal(document.activeElement, emailCheckInput);

	const signInElt = document.getElementById("signIn");
	const signInInput = signInElt.querySelector("input[type='password']");
	const getSignInHidden = spyFocusOrder(signInElt, signInInput);
	const signIn = new SignInForm({}, signInElt);
	signIn.data = { email: "user@example.test" };
	signIn.show();
	assert.equal(getSignInHidden(), false);
	assert.equal(document.activeElement, signInInput);

	const forgotElt = document.getElementById("forgotPassword");
	const forgotInput = forgotElt.querySelector("input[type='email']");
	const getForgotHidden = spyFocusOrder(forgotElt, forgotInput);
	const forgot = new ForgotPasswordForm({}, forgotElt);
	forgot.data = { email: "" };
	forgot.show();
	assert.equal(getForgotHidden(), false);
	assert.equal(document.activeElement, forgotInput);
});

test("test_successful_password_login_leaves_tracking_to_the_server", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/users/login",
		html: '<meta name="analytics" content="true"><input id="token" value="csrf">',
	});
	const { calls } = mockFetch(t, ({ url }) => {
		if (url.pathname === "/l/token") return new Response("fresh-csrf");
		if (url.pathname === "/users/login-identity") {
			return Response.json({ success: true, redirect: "#signed-in" });
		}
		if (url.pathname === "/analytics/track") return Response.json({});
	});
	const { handleIdentityUser } = await import(
		"../../src/script/login/tools.ts"
	);
	await handleIdentityUser(
		{ email: "member@example.test", idToken: "identity-token" },
		{ remember: () => false, showError: assert.fail },
	);
	assert.equal(window.location.hash, "#signed-in");
	assert.deepEqual(
		calls
			.filter(({ method }) => method === "POST")
			.map(({ url }) => url.pathname),
		["/users/login-identity"],
	);
});

test("test_handle_identity_user_recovers_from_network_and_non_json_errors", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/users/login" });

	const user = {
		displayName: "Member",
		email: "member@example.test",
		idToken: "identity-token",
	};

	let tokenImpl = async () => "csrf-token";
	let fetchImpl = async () => {
		throw new TypeError("Failed to fetch");
	};
	mockFetch(t, () => fetchImpl());

	const { handleIdentityUser } = await esmock.strict(
		"../../src/script/login/tools.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					csrfFailed: () => false,
					token: () => tokenImpl(),
				},
			},
		},
	);

	const errors = [];
	const form = {
		auth: {},
		getToken: () => "fallback-token",
		remember: () => false,
		showError(message) {
			errors.push(message);
		},
		showConfirmation(message) {
			throw new Error(`Unexpected confirmation: ${message}`);
		},
	};

	// Network rejection from /users/login-identity
	await handleIdentityUser(user, form);
	assert.deepEqual(errors, ["System error. Please try again."]);

	// Non-JSON 502 HTML proxy response
	errors.length = 0;
	fetchImpl = async () =>
		new Response("<html><body>502 Bad Gateway</body></html>", {
			status: 502,
			headers: { "Content-Type": "text/html" },
		});
	await handleIdentityUser(user, form);
	assert.deepEqual(errors, ["System error. Please try again."]);

	// CSRF token refresh rejection
	errors.length = 0;
	tokenImpl = async () => {
		throw new TypeError("Token endpoint offline");
	};
	await handleIdentityUser(user, form);
	assert.deepEqual(errors, ["System error. Please try again."]);
});

test("test_login_forms_reset_action_button_on_identity_handoff_errors", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/users/login",
		html: `
			<input id="token" type="hidden" value="page-csrf-token" />
			<div id="ownerSetup" class="hidden">
				<div data-role="owner-google-setup" class="hidden">
					<div data-role="error" class="hidden"></div>
				</div>
				<div data-role="owner-password-setup">
					<div data-role="error" class="hidden"></div>
					<div data-role="success" class="hidden"></div>
					<input type="password" />
					<button data-role="signin">
						<span data-role="icon" data-visible="false"></span>
						<span data-role="text">Create Password</span>
					</button>
				</div>
			</div>
			<div id="firstTimeSetup" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<input type="password" />
				<button data-role="signin">
					<span data-role="icon" data-visible="false"></span>
					<span data-role="text">Create Password</span>
				</button>
				<button data-role="back-to-email">Back</button>
			</div>
			<div id="signIn" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<input type="password" />
				<button data-role="signin">
					<span data-role="icon" data-visible="false"></span>
					<span data-role="text">Sign In</span>
				</button>
				<button data-role="show-forgot-form">Forgot?</button>
				<button data-role="back-to-email">Back</button>
			</div>
			<div id="verifyEmail" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<input type="email" name="email" />
				<input type="password" />
				<button data-role="signin">
					<span data-role="icon" data-visible="false"></span>
					<span data-role="text">Sign In</span>
				</button>
				<button data-role="show-forgot-form">Forgot?</button>
			</div>
		`,
	});

	const identityUser = {
		idToken: "id-token",
		email: "member@example.test",
		displayName: "Member",
	};
	const auth = {
		signUp: async () => identityUser,
		signInWithPassword: async () => identityUser,
		applyActionCode: async () => {},
	};

	// First verify end-to-end recovery with real handleIdentityUser on network & 502 HTML errors.
	let handoffMode = "network";
	let identityCalls = 0;
	mockFetch(t, ({ url }) => {
		if (url.pathname === "/l/token") {
			return new Response("fresh-csrf", {
				status: 200,
				headers: { "Content-Type": "text/plain" },
			});
		}
		if (url.pathname === "/users/login-identity") {
			identityCalls += 1;
			if (handoffMode === "network") {
				throw new TypeError("Failed to fetch");
			}
			return new Response("<html>503 Service Unavailable</html>", {
				status: 503,
				headers: { "Content-Type": "text/html" },
			});
		}
	});

	const { OwnerSetupForm, FirstTimeSetupForm, SignInForm, VerifyEmailForm } =
		await import("../../src/script/login/forms.ts");

	const assertButtonRecovered = (container, expectedText, expectedError) => {
		const button = container.querySelector("[data-role='signin']");
		const iconSlot = button.querySelector("[data-role='icon']");
		const textSlot = button.querySelector("[data-role='text']");
		const errorSlot =
			container.querySelector(
				"[data-role='owner-password-setup'] [data-role='error']",
			) || container.querySelector("[data-role='error']");
		assert.equal(iconSlot.dataset.visible, "false");
		assert.equal(iconSlot.children.length, 0);
		assert.equal(textSlot.textContent, expectedText);
		assert.equal(errorSlot.classList.contains("hidden"), false);
		assert.equal(errorSlot.textContent, expectedError);
	};

	const ownerEl = document.getElementById("ownerSetup");
	const ownerForm = new OwnerSetupForm(auth, ownerEl);
	ownerForm.data = { email: "owner@example.test" };
	ownerForm.show();
	ownerForm.password.value = "secret-pass";
	handoffMode = "network";
	await ownerForm.handleSignIn();
	assertButtonRecovered(
		ownerEl,
		"Create Password",
		"System error. Please try again.",
	);

	const firstTimeEl = document.getElementById("firstTimeSetup");
	const firstTimeForm = new FirstTimeSetupForm(auth, firstTimeEl);
	firstTimeForm.data = { email: "member@example.test" };
	firstTimeForm.show();
	firstTimeForm.password.value = "secret-pass";
	handoffMode = "html-503";
	await firstTimeForm.handleSignIn();
	assertButtonRecovered(
		firstTimeEl,
		"Create Password",
		"System error. Please try again.",
	);

	const signInEl = document.getElementById("signIn");
	const signInForm = new SignInForm(auth, signInEl);
	signInForm.data = { email: "member@example.test" };
	signInForm.show();
	signInForm.password.value = "secret-pass";
	handoffMode = "network";
	await signInForm.handleSignIn();
	assertButtonRecovered(signInEl, "Sign In", "System error. Please try again.");

	const verifyEl = document.getElementById("verifyEmail");
	localStorage.setItem("verificationEmail", "member@example.test");
	const verifyForm = new VerifyEmailForm(auth, verifyEl);
	verifyForm.data = { code: "oob-code" };
	verifyForm.show();
	await Promise.resolve();
	await Promise.resolve();
	verifyForm.password.value = "secret-pass";
	handoffMode = "html-503";
	await verifyForm.handleSignIn();
	assertButtonRecovered(verifyEl, "Sign In", "System error. Please try again.");
	assert.equal(identityCalls, 4);

	// Also prove all 4 callers return handleIdentityUser(...) into their .catch(...) chain.
	const { setActionButtonSlots } = await import(
		"../../src/script/shared/icons.ts"
	);
	const mockedForms = await esmock.strict("../../src/script/login/forms.ts", {
		"../../src/script/shared/icons.ts": { setActionButtonSlots },
		"../../src/script/login/error.ts": { captureLoginError() {} },
		"../../src/script/login/tools.ts": {
			authErrorCode: () => undefined,
			checkUserStatus: async () => {},
			getAuthErrorMessage: () => "Authentication failed. Please try again.",
			handleIdentityUser: async () => {
				throw new Error("unexpected downstream rejection");
			},
		},
	});

	for (const [FormClass, id, label, extraSetup] of [
		[
			mockedForms.OwnerSetupForm,
			"ownerSetup",
			"Create Password",
			(f) => {
				f.data = { email: "owner@example.test" };
				f.show();
				f.password.value = "secret-pass";
			},
		],
		[
			mockedForms.FirstTimeSetupForm,
			"firstTimeSetup",
			"Create Password",
			(f) => {
				f.data = { email: "member@example.test" };
				f.show();
				f.password.value = "secret-pass";
			},
		],
		[
			mockedForms.SignInForm,
			"signIn",
			"Sign In",
			(f) => {
				f.data = { email: "member@example.test" };
				f.show();
				f.password.value = "secret-pass";
			},
		],
		[
			mockedForms.VerifyEmailForm,
			"verifyEmail",
			"Sign In",
			async (f) => {
				localStorage.setItem("verificationEmail", "member@example.test");
				f.data = { code: "oob-code" };
				f.show();
				await Promise.resolve();
				await Promise.resolve();
				f.password.value = "secret-pass";
			},
		],
	]) {
		const el = document.getElementById(id);
		const instance = new FormClass(auth, el);
		await extraSetup(instance);
		await instance.handleSignIn();
		assertButtonRecovered(
			el,
			label,
			"Authentication failed. Please try again.",
		);
	}
});

test("test_email_password_step_preserves_signin_button_optionality_and_sync", async (t) => {
	createBrowser(t, {
		html: `
			<div id="signInNoButton" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<input type="password" value="stale-secret" />
				<button data-role="show-forgot-form">Forgot?</button>
				<button data-role="back-to-email">Back</button>
			</div>
			<div id="firstTimeNoButton" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<input type="password" />
				<button data-role="back-to-email">Back</button>
			</div>
			<div id="firstTimeValid" class="hidden">
				<div data-role="error" class="hidden"></div>
				<div data-role="success" class="hidden"></div>
				<div data-role="selected-email"></div>
				<input type="hidden" name="email" />
				<input type="password" value="stale-secret" />
				<button data-role="signin"><span data-role="text">Create Password</span></button>
				<button data-role="back-to-email">Back</button>
			</div>
		`,
	});
	const { FirstTimeSetupForm, SignInForm } = await import(
		"../../src/script/login/forms.ts"
	);

	// SignInForm tolerates an absent [data-role='signin'] button and syncs banner + fields.
	const signInEl = document.getElementById("signInNoButton");
	const signIn = new SignInForm({}, signInEl);
	signIn.data = {
		email: "person@example.test",
		action: "existing-account",
	};
	signIn.show();
	assert.equal(signIn.signinButton, null);
	assert.equal(signIn.email.value, "person@example.test");
	assert.equal(signIn.selectedEmail.textContent, "person@example.test");
	assert.equal(signIn.password.value, "");
	assert.equal(
		signInEl.querySelector("[data-role='success']").textContent,
		"Your password is already set. Sign in to continue.",
	);

	let backEvents = 0;
	document.addEventListener("login:show-email-check", () => {
		backEvents += 1;
	});
	signInEl.querySelector("[data-role='back-to-email']").click();
	assert.equal(backEvents, 1);

	// FirstTimeSetupForm requires [data-role='signin'].
	const missingBtnEl = document.getElementById("firstTimeNoButton");
	const missingBtnForm = new FirstTimeSetupForm({}, missingBtnEl);
	assert.throws(
		() => missingBtnForm.show(),
		/Missing login control: \[data-role='signin'\]/,
	);

	// FirstTimeSetupForm syncs email/selectedEmail, clears password, and wires back button.
	const firstTimeEl = document.getElementById("firstTimeValid");
	const firstTime = new FirstTimeSetupForm({}, firstTimeEl);
	firstTime.data = { email: "newuser@example.test" };
	firstTime.show();
	assert.equal(firstTime.email.value, "newuser@example.test");
	assert.equal(firstTime.selectedEmail.textContent, "newuser@example.test");
	assert.equal(firstTime.password.value, "");
	assert.equal(document.activeElement, firstTime.password);
	firstTimeEl.querySelector("[data-role='back-to-email']").click();
	assert.equal(backEvents, 2);
});
