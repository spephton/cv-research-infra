// Browser sign-in: authorisation code with PKCE against the hosted sign-in page.
// Tokens live in sessionStorage, so they go when the tab closes.

type AuthConfig = { mode: "cognito"; domain: string; client_id: string } | { mode: "token" };

const TOKEN_KEY = "cvr.token";
const VERIFIER_KEY = "cvr.pkce.verifier";
const STATE_KEY = "cvr.pkce.state";

const redirectUri = () => `${location.origin}/`;

function base64url(bytes: Uint8Array): string {
  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function randomString(): string {
  return base64url(crypto.getRandomValues(new Uint8Array(48)));
}

async function startLogin(config: Extract<AuthConfig, { mode: "cognito" }>): Promise<never> {
  const verifier = randomString();
  const state = randomString();
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(STATE_KEY, state);
  const query = new URLSearchParams({
    response_type: "code",
    client_id: config.client_id,
    redirect_uri: redirectUri(),
    scope: "openid",
    state,
    code_challenge: base64url(new Uint8Array(digest)),
    code_challenge_method: "S256",
  });
  location.assign(`${config.domain}/oauth2/authorize?${query}`);
  return new Promise<never>(() => {});
}

async function finishLogin(
  config: Extract<AuthConfig, { mode: "cognito" }>,
  code: string,
  state: string | null,
): Promise<string> {
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  if (!verifier || state !== sessionStorage.getItem(STATE_KEY)) {
    throw new Error("The sign-in reply did not match this browser tab. Try again.");
  }
  const response = await fetch(`${config.domain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: config.client_id,
      code,
      redirect_uri: redirectUri(),
      code_verifier: verifier,
    }),
  });
  if (!response.ok) throw new Error("Sign-in failed while exchanging the code.");
  const tokens = (await response.json()) as { access_token: string };
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  return tokens.access_token;
}

/** Returns a bearer token, redirecting to the sign-in page when there is none. */
export async function ensureToken(askForToken: () => Promise<string>): Promise<string> {
  const stored = sessionStorage.getItem(TOKEN_KEY);
  if (stored) return stored;
  const config = (await (await fetch("/v1/auth/config")).json()) as AuthConfig;
  let token: string;
  if (config.mode === "cognito") {
    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    if (!code) return startLogin(config);
    token = await finishLogin(config, code, params.get("state"));
    history.replaceState(null, "", location.pathname);
  } else {
    token = await askForToken();
  }
  sessionStorage.setItem(TOKEN_KEY, token);
  return token;
}

export function signOut(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  location.assign(location.pathname);
}
