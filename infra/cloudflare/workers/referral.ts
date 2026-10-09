/**
 * tijori.ai/r/{code} — referral click Worker (T-116; design §11.1, REQ-REF-002/004/007).
 *
 * 1. Computes the visitor hash at the edge: SHA-256 over a salt that rotates
 *    daily, the visitor's /24 (IPv4) or /48 (IPv6) network and the user agent.
 *    The IP and user agent never leave the edge (REQ-REF-004).
 * 2. Calls POST /api/v1/public/referrals/click, signed with HMAC-SHA256 over
 *    "{timestamp}.{body}" with the shared edge secret.
 * 3. Redirects to the Tijori landing page, which identifies Tijori as the
 *    platform and data custodian (REQ-REF-007). If the API returned a token,
 *    it is set as the tj_ref cookie for 90 days.
 *
 * Any failure still redirects to the landing page, without a cookie: a
 * visitor is never blocked by referral tracking.
 *
 * Bindings (wrangler secrets / vars):
 *   EDGE_SECRET      shared with the API (TJ_REFERRAL_EDGE_SECRET), >= 32 chars
 *   VISITOR_SALT     a secret mixed with the date to make the daily salt
 *   API_ORIGIN       e.g. https://partner.tijori.ai
 *   LANDING_URL      e.g. https://tijori.ai/join
 */

export interface Env {
  EDGE_SECRET: string;
  VISITOR_SALT: string;
  API_ORIGIN: string;
  LANDING_URL: string;
}

const CODE = /^[0-9A-HJKMNP-TV-Z]{8}$/;
const CAMPAIGN = /^[A-Z0-9][A-Z0-9_-]{1,39}$/;
const COOKIE_MAX_AGE_S = 90 * 24 * 3600;
const API_TIMEOUT_MS = 1500;

const encoder = new TextEncoder();

function hex(buffer: ArrayBuffer): string {
  return [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function sha256(text: string): Promise<string> {
  return hex(await crypto.subtle.digest("SHA-256", encoder.encode(text)));
}

async function hmac(secret: string, message: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  return hex(await crypto.subtle.sign("HMAC", key, encoder.encode(message)));
}

/** The /24 (IPv4) or /48 (IPv6) network: enough to dedupe, not to identify. */
export function network(ip: string): string {
  if (ip.includes(":")) return ip.split(":").slice(0, 3).join(":") + "::/48";
  return ip.split(".").slice(0, 3).join(".") + ".0/24";
}

function landing(env: Env, token: string | null): Response {
  const headers = new Headers({ Location: env.LANDING_URL, "Cache-Control": "no-store" });
  if (token) {
    headers.append(
      "Set-Cookie",
      `tj_ref=${token}; Max-Age=${COOKIE_MAX_AGE_S}; Path=/; Domain=tijori.ai; Secure; HttpOnly; SameSite=Lax`,
    );
  }
  return new Response(null, { status: 302, headers });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const code = (url.pathname.split("/")[2] ?? "").toUpperCase();
    if (request.method !== "GET" || !CODE.test(code)) return landing(env, null);
    const campaignParam = (url.searchParams.get("c") ?? "").toUpperCase();
    const campaign = CAMPAIGN.test(campaignParam) ? campaignParam : undefined;

    const ip = request.headers.get("CF-Connecting-IP") ?? "";
    const ua = request.headers.get("User-Agent") ?? "";
    const day = new Date().toISOString().slice(0, 10);
    const visitorHash = await sha256(`${env.VISITOR_SALT}:${day}|${network(ip)}|${ua}`);
    // Cloudflare Bot Management score (1 = automated, 99 = human); 50 if absent.
    const cf = (request as Request & { cf?: { botManagement?: { score?: number } } }).cf;
    const botScore = Math.min(99, Math.max(1, cf?.botManagement?.score ?? 50));

    const body = JSON.stringify({ code, campaign, visitor_hash: visitorHash, bot_score: botScore });
    const timestamp = Math.floor(Date.now() / 1000).toString();
    try {
      const response = await fetch(`${env.API_ORIGIN}/api/v1/public/referrals/click`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Tj-Edge-Timestamp": timestamp,
          "X-Tj-Edge-Signature": await hmac(env.EDGE_SECRET, `${timestamp}.${body}`),
        },
        body,
        signal: AbortSignal.timeout(API_TIMEOUT_MS),
      });
      if (!response.ok) return landing(env, null);
      const result = (await response.json()) as { token: string | null };
      return landing(env, typeof result.token === "string" ? result.token : null);
    } catch {
      return landing(env, null);
    }
  },
};
