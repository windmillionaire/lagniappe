import {
	AuthMethodForm,
	EmailCheckForm,
	FirstTimeSetupForm,
	ForgotPasswordForm,
	type LoginForms,
	OwnerSetupForm,
	ResetPasswordForm,
	SignInForm,
	setLoginActionButton,
	VerifyEmailForm,
} from "./login/forms.ts";
import {
	IdentityPlatformClient,
	type IdentityPlatformConfig,
} from "./login/identity.ts";
import { initializeLogoutForms } from "./shared/logout.ts";
import { request } from "./shared/request.ts";
import { withTransition } from "./shared/transitions.ts";
import { installUpstreamUnavailableBanner } from "./shared/upstreamUnavailable.ts";

initializeLogoutForms();
installUpstreamUnavailableBanner();

const GIS_MIN_BUTTON_WIDTH = 240;
const GIS_MAX_BUTTON_WIDTH = 400;
const LOGIN_CARD_MAX_WIDTH = 448; // Tailwind max-w-md
const LOGIN_CARD_CHROME_WIDTH = 50; // p-6 (48px) + border (2px)

export function computeGoogleSignInWidth(viewportWidth: number): number {
	const mainPadding =
		viewportWidth >= 1024 ? 64 : viewportWidth >= 640 ? 48 : 32;
	const cardWidth = Math.min(LOGIN_CARD_MAX_WIDTH, viewportWidth - mainPadding);
	const innerWidth = Math.floor(cardWidth - LOGIN_CARD_CHROME_WIDTH);
	return Math.max(
		GIS_MIN_BUTTON_WIDTH,
		Math.min(GIS_MAX_BUTTON_WIDTH, innerWidth),
	);
}

export function syncGoogleSignInButtonWidths(
	root: ParentNode = document,
	viewportWidth = typeof window !== "undefined" ? window.innerWidth : 0,
): number | null {
	const buttons = root.querySelectorAll<HTMLElement>(".g_id_signin");
	if (
		!buttons.length ||
		!Number.isFinite(viewportWidth) ||
		viewportWidth <= 0
	) {
		return null;
	}
	const width = computeGoogleSignInWidth(viewportWidth);
	for (const button of buttons) {
		button.dataset.width = String(width);
	}
	return width;
}

syncGoogleSignInButtonWidths();

const REMEMBER_COOKIE_NAME = "lagniappe_remember";

function initializeAgentLoginForms(root = document) {
	root.addEventListener("submit", async (event) => {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		const route = form.dataset.route || form.action;
		if (!route.endsWith("/users/agent-login")) return;

		event.preventDefault();
		if (form.dataset.submitting === "true") return;
		form.dataset.submitting = "true";

		const submitter = event.submitter;
		const submitText =
			submitter?.querySelector("[data-role='text']")?.textContent ||
			submitter?.textContent?.trim();
		const error = form.querySelector("[data-role='error']");
		error?.classList.add("hidden");
		if (
			submitter instanceof HTMLButtonElement ||
			submitter instanceof HTMLInputElement
		) {
			submitter.disabled = true;
			setLoginActionButton(submitter, "Signing In", "spinner");
		}

		const response = await request.post(route, new FormData(form));
		if (response?.redirect) {
			window.location.href = response.redirect;
			return;
		}

		if (error) {
			error.textContent = response?.error || "Authentication failed.";
			error.classList.remove("hidden");
		}
		form.dataset.submitting = "false";
		if (
			submitter instanceof HTMLButtonElement ||
			submitter instanceof HTMLInputElement
		) {
			submitter.disabled = false;
			setLoginActionButton(submitter, submitText);
		}
	});
}

initializeAgentLoginForms();

function initializeOAuthForms(root = document) {
	root.addEventListener("submit", (event) => {
		const form = event.target;
		if (
			!(form instanceof HTMLFormElement) ||
			!form.hasAttribute("data-oauth-form")
		)
			return;
		if (form.dataset.submitting === "true") {
			event.preventDefault();
			return;
		}
		form.dataset.submitting = "true";
		const button = event.submitter;
		if (!(button instanceof HTMLElement)) return;
		button.dataset.idleText =
			button.querySelector("[data-role='text']")?.textContent ||
			button.textContent.trim();
		button.setAttribute("aria-busy", "true");
		button.setAttribute("aria-disabled", "true");
		setLoginActionButton(button, button.dataset.idleText, "spinner");
		// Keep native navigation and the submitter's name/value. Disabling it
		// here would omit the Allow/Cancel decision from the actual POST.
	});
	window.addEventListener("pageshow", () => {
		for (const form of root.querySelectorAll<HTMLFormElement>(
			"form[data-oauth-form]",
		)) {
			delete form.dataset.submitting;
			for (const button of form.querySelectorAll<HTMLButtonElement>(
				"button[data-idle-text]",
			)) {
				setLoginActionButton(button, button.dataset.idleText);
				button.removeAttribute("aria-busy");
				button.removeAttribute("aria-disabled");
			}
		}
	});
}

initializeOAuthForms();

async function initializeIdentityPlatform() {
	try {
		const response = await fetch("/l/identity-config");
		const config: IdentityPlatformConfig | null = await response.json();
		return new IdentityPlatformClient(config);
	} catch (error) {
		console.error("Failed to initialize Identity Platform:", error);
		throw error;
	}
}

function loginFormElement(id: string): HTMLElement {
	const form = document.getElementById(id);
	if (!form) throw new Error(`Missing login form: ${id}`);
	return form;
}

if (document.getElementById("emailCheck")) {
	const auth = await initializeIdentityPlatform();

	const ownerSetup = document.body.hasAttribute("data-owner-setup");
	const ownerEmail = document.body.getAttribute("data-owner-email");
	const authError = document.body.getAttribute("data-auth-error");
	const mode = document.body.getAttribute("data-mode");
	const code = document.body.getAttribute("data-code");

	const forms: Partial<{
		resetPassword: ResetPasswordForm;
		verifyEmail: VerifyEmailForm;
		ownerSetup: OwnerSetupForm;
		authMethod: AuthMethodForm;
		signIn: SignInForm;
		emailCheck: EmailCheckForm;
		firstTimeSetup: FirstTimeSetupForm;
		forgotPassword: ForgotPasswordForm;
	}> = {};

	const rememberPreference = () => {
		const cookie = document.cookie
			.split("; ")
			.find((entry) => entry.startsWith(`${REMEMBER_COOKIE_NAME}=`));
		if (!cookie) return true;
		return cookie.split("=")[1] !== "0";
	};

	const syncRememberInputs = () => {
		const remember = rememberPreference();
		document
			.querySelectorAll<HTMLInputElement>("input[name='remember-me']")
			.forEach((input) => {
				input.checked = remember;
			});
	};

	const setRememberPreference = (remember: boolean) => {
		const secure = window.location.protocol === "https:" ? "; Secure" : "";
		// biome-ignore lint/suspicious/noDocumentCookie: this stores a non-sensitive UI preference for Google redirect login.
		document.cookie = `${REMEMBER_COOKIE_NAME}=${remember ? "1" : "0"}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
		syncRememberInputs();
	};

	const showForm = (form: LoginForms) => {
		withTransition(() => {
			Object.values(forms).forEach((form) => {
				if (form) form.hide();
			});
			form.show();
			syncRememberInputs();
		});
	};

	if (mode === "resetPassword") {
		const resetPasswordForm = loginFormElement("resetPassword");
		forms.resetPassword = new ResetPasswordForm(auth, resetPasswordForm);
		forms.resetPassword.data.code = code;
		showForm(forms.resetPassword);
	} else if (mode === "verifyEmail") {
		const verifyEmailForm = loginFormElement("verifyEmail");
		forms.verifyEmail = new VerifyEmailForm(auth, verifyEmailForm);
		forms.verifyEmail.data.code = code;
		showForm(forms.verifyEmail);
	} else if (ownerSetup) {
		const ownerSetupForm = loginFormElement("ownerSetup");
		forms.ownerSetup = new OwnerSetupForm(auth, ownerSetupForm);
		forms.ownerSetup.data = { email: ownerEmail, error: authError };
		showForm(forms.ownerSetup);
	} else {
		const authMethodForm = loginFormElement("authMethod");
		forms.authMethod = new AuthMethodForm(auth, authMethodForm);
		forms.authMethod.data = { error: authError };
		showForm(forms.authMethod);
	}

	document.addEventListener("login:show-auth-method", () => {
		if (!forms.authMethod) {
			const formElt = loginFormElement("authMethod");
			forms.authMethod = new AuthMethodForm(auth, formElt);
		}
		forms.authMethod.data = {};
		showForm(forms.authMethod);
	});

	document.addEventListener("login:show-signin", (event) => {
		if (!forms.signIn) {
			const formElt = loginFormElement("signIn");
			forms.signIn = new SignInForm(auth, formElt);
		}
		forms.signIn.data = { ...event.detail };
		showForm(forms.signIn);
	});

	document.addEventListener("login:show-email-check", () => {
		if (!forms.emailCheck) {
			const formElt = loginFormElement("emailCheck");
			forms.emailCheck = new EmailCheckForm(auth, formElt);
		}
		showForm(forms.emailCheck);
	});

	document.addEventListener("login:show-first-time-setup", (event) => {
		if (!forms.firstTimeSetup) {
			const formElt = loginFormElement("firstTimeSetup");
			forms.firstTimeSetup = new FirstTimeSetupForm(auth, formElt);
		}
		const form = forms.firstTimeSetup;
		form.data = { ...event.detail };
		showForm(form);
	});

	document.addEventListener("login:show-forgot-form", (event) => {
		if (!forms.forgotPassword) {
			const formElt = loginFormElement("forgotPassword");
			forms.forgotPassword = new ForgotPasswordForm(auth, formElt);
		}
		const form = forms.forgotPassword;
		form.data = { ...event.detail };
		showForm(form);
	});

	document.addEventListener("change", (event) => {
		const input = event.target;
		if (
			input instanceof HTMLInputElement &&
			input.matches("input[name='remember-me']")
		) {
			setRememberPreference(input.checked);
		}
	});
}
