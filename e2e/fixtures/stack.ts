import { createHmac } from 'node:crypto';
import { expect, type Locator, type Page } from '@playwright/test';

// The e2e stack's control API (backend/scripts/e2e_stack.py): the outside world for the tests.
export const CONTROL = 'http://127.0.0.1:8204';
export const PARTNER_API = 'http://127.0.0.1:8201/api/v1/partner';

export interface Person {
  id: string;
  email: string;
  password: string;
  totp_secret: string;
}

export interface Partner {
  org_id: string;
  owner: Person;
  advisor: Person;
  referral_code: string;
}

async function control<T>(path: string, body: unknown = {}, method = 'POST'): Promise<T> {
  const res = await fetch(`${CONTROL}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: method === 'GET' ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`control ${path}: ${res.status} ${await res.text()}`);
  return (await res.json()) as T;
}

export const seedPartner = (): Promise<Partner> => control<Partner>('/seed/partner');
export const seedFamily = (contact: string, name = 'Mehta Family'): Promise<{ family_id: string }> =>
  control('/seed/family', { contact, name });
export const familyAccepts = (familyId: string) => control(`/family/${familyId}/accept-latest`);
export const familyApproves = (familyId: string) => control(`/family/${familyId}/approve-latest`);
export const familyRevokesAll = (familyId: string) => control<{ revoked: number }>(`/family/${familyId}/revoke-all`);
export const coreEvent = (type: string, familyId: string | null, data: Record<string, unknown>) =>
  control('/core/event', { type, family_id: familyId, data });
export const runJob = (name: string) => control(`/jobs/${name}`);
// A visitor clicks the partner's link, signs up and pays (edge Worker + core platform).
export const referredCustomerPays = (code: string) => control('/referral/signup-and-pay', { code });

// RFC 6238 TOTP (SHA-1, 6 digits, 30 s): the authenticator app, for the tests.
export function totp(secret: string, offsetSteps = 0): string {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const ch of secret.replace(/=+$/, '').toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + offsetSteps));
  const mac = createHmac('sha1', key).update(counter).digest();
  const offset = mac[mac.length - 1] & 0xf;
  const code = (mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return code.toString().padStart(6, '0');
}

// Flutter web draws to a canvas; its semantics tree (roles and labels) is switched on through a
// placeholder button. Tests then find everything by accessible name, as assistive technology does.
export async function openApp(page: Page, path = '/'): Promise<void> {
  await page.goto(path);
  await page.waitForFunction(() => document.querySelector('flt-semantics-placeholder') || document.querySelector('flt-semantics'));
  await page.evaluate(() => (document.querySelector('flt-semantics-placeholder') as HTMLElement | null)?.click());
  await expect(page.getByRole('group').first()).toBeVisible();
}

// Flutter creates the real <input> only when a field is focused, so type as a person would:
// focus the field, then use the keyboard (Playwright's fill() would target the semantics node).
export async function typeInto(page: Page, field: Locator, text: string): Promise<void> {
  await field.click();
  // Flutter attaches the field's editing <input> asynchronously after the tap; until then focus
  // may still be on the previous screen's input. Give it a moment, then check focus.
  await page.waitForTimeout(400);
  await page.waitForFunction(() => ['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName ?? ''));
  await page.keyboard.type(text);
}

export async function enterCredentials(page: Page, who: Person): Promise<void> {
  await openApp(page, '/');
  await typeInto(page, page.getByRole('textbox', { name: 'Work email' }), who.email);
  await typeInto(page, page.getByRole('textbox', { name: 'Password' }), who.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('button', { name: 'Verify' })).toBeVisible();
}

export async function enterCode(page: Page, code: string): Promise<void> {
  const field = page.getByRole('textbox', { name: '6-digit code' });
  await expect(field).toBeVisible();
  await typeInto(page, field, code);
  await page.getByRole('button', { name: 'Verify' }).click();
}

export async function signIn(page: Page, who: Person): Promise<void> {
  await enterCredentials(page, who);
  await enterCode(page, totp(who.totp_secret));
  await expect(page.getByRole('button', { name: 'Dashboard', exact: true }).first()).toBeVisible();
}

export async function nav(page: Page, label: string): Promise<void> {
  await page.getByRole('button', { name: label, exact: true }).first().click();
}

// Text the user can see. Flutter puts some text in text nodes and merges other text (table rows,
// chips) into accessible labels, so match either.
export function seen(page: Page, text: string): Locator {
  return page.getByText(text).or(page.getByLabel(text)).first();
}

// An API session for setup steps a test is not about (the browser journey stays in the UI).
// Signs in with the next TOTP step, so it never reuses the code the browser used.
export async function apiSession(who: Person): Promise<(path: string, body?: unknown, method?: string) => Promise<any>> {
  const post = async (path: string, body: unknown, headers: Record<string, string> = {}) => {
    const res = await fetch(`${PARTNER_API}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers },
      body: JSON.stringify(body),
    });
    return { status: res.status, body: await res.json() };
  };
  const first = await post('/auth/login', { email: who.email, password: who.password });
  const verify = await post('/auth/mfa/verify', {
    challenge_id: first.body.challenge_id,
    method: 'TOTP',
    code: totp(who.totp_secret, 1),
  });
  if (verify.status !== 200) throw new Error(`api sign-in failed: ${JSON.stringify(verify.body)}`);
  const token = verify.body.access_token as string;
  return async (path: string, body?: unknown, method = body === undefined ? 'GET' : 'POST') => {
    const res = await fetch(`${PARTNER_API}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        'Idempotency-Key': `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${JSON.stringify(json)}`);
    return json;
  };
}
