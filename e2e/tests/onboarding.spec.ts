import { expect, test } from '@playwright/test';
import { CONTROL, openApp, seen, totp, typeInto } from '../fixtures/stack';

const PUBLIC = 'http://127.0.0.1:8201/api/v1/public';
const PARTNER = 'http://127.0.0.1:8201/api/v1/partner';
const ADMIN = 'http://127.0.0.1:8203/api/v1/admin/partners';

async function json(url: string, init: RequestInit = {}): Promise<any> {
  const res = await fetch(url, { ...init, headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) } });
  const body = res.status === 204 ? {} : await res.json();
  if (!res.ok) throw new Error(`${init.method ?? 'GET'} ${url}: ${res.status} ${JSON.stringify(body)}`);
  return body;
}

// Journey 2: onboarding to activation (REQ-ONB-001 – 010). The browser covers the parts a new
// partner meets first: the emailed invitation link, choosing a password, and setting up the
// authenticator. The wizard's sections are covered by widget tests, so the journey fills them
// through the API; Tijori's review runs on the admin API.
test('an applicant becomes an active partner', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const email = `apply-${Date.now()}@e2e.tijori.ai`;
  const password = 'saffron kettle orbit lantern moss 7491';
  await json(`${PUBLIC}/partner-applications`, {
    method: 'POST',
    body: JSON.stringify({
      organisation_name: 'Shah Advisory LLP',
      partner_type: 'CHARTERED_ACCOUNTANT',
      owner_name: 'Nina Shah',
      email,
      phone: '+919876543210',
      turnstile_token: 'ok',
      privacy_notice_accepted: true,
    }),
  });

  // The invitation email's link, opened in the browser.
  const mail = await json(`${CONTROL}/mail/latest?to=${encodeURIComponent(email)}`);
  const link = new URL(mail.link);
  await openApp(page, link.pathname + link.hash);
  await typeInto(page, page.getByRole('textbox', { name: 'New password' }), password);
  await typeInto(page, page.getByRole('textbox', { name: 'Confirm password' }), password);
  await page.getByRole('button', { name: 'Save password' }).click();
  await page.getByRole('button', { name: 'Sign in' }).click();
  await typeInto(page, page.getByRole('textbox', { name: 'Work email' }), email);
  await typeInto(page, page.getByRole('textbox', { name: 'Password' }), password);
  await page.getByRole('button', { name: 'Continue' }).click();

  // Authenticator setup: copy the key, as a person would into their app.
  await page.getByRole('button', { name: 'Copy setup key' }).click();
  const secret = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\s+/g, '');
  expect(secret).toMatch(/^[A-Z2-7]{16,}$/);
  // Move the pointer off the copy button, so its tooltip does not cover the code field.
  await page.mouse.move(5, 5);
  await page.waitForTimeout(1500);
  await typeInto(page, page.getByRole('textbox', { name: '6-digit code from your app' }), totp(secret));
  await page.getByRole('button', { name: 'Confirm' }).click();
  // Recovery codes are shown once; the partner must confirm saving them.
  await page.getByRole('checkbox', { name: 'I have saved my recovery codes' }).click();
  await page.getByRole('button', { name: 'Continue to Tijori Partner' }).click();
  await expect(seen(page, 'Onboarding')).toBeVisible(); // the organisation is still a draft

  // The wizard (API): sections, agreements, submit. A fresh session on the next TOTP step.
  const first = await json(`${PARTNER}/auth/login`, { method: 'POST', body: JSON.stringify({ email, password }) });
  const session = await json(`${PARTNER}/auth/mfa/verify`, {
    method: 'POST',
    body: JSON.stringify({ challenge_id: first.challenge_id, method: 'TOTP', code: totp(secret, 1) }),
  });
  const auth = { Authorization: `Bearer ${session.access_token}` };
  const sections: Record<string, unknown> = {
    organisation: {
      legal_name: 'Shah Advisory LLP',
      display_name: 'Shah Advisory',
      pan: `ABCPS${String(Date.now()).slice(-4)}F`,
      registered_address: { line1: '4 FC Road', city: 'Pune', state: 'Maharashtra', pincode: '411004' },
    },
    contacts: {
      primary_contact: { name: 'Nina Shah', email, phone: '+919876543210' },
      phone: '+912012345678',
      email,
    },
    professional: {
      professional_registrations: [{ body: 'ICAI', number: '654321' }],
      years_experience: 9,
      languages: ['English', 'Marathi'],
    },
    locations: { office_locations: [{ city: 'Pune', state: 'Maharashtra', pincode: '411004' }] },
    commercial: { client_base_desc: 'Families with property in Pune.', expected_families: '11-50' },
  };
  for (const [name, body] of Object.entries(sections)) {
    await json(`${PARTNER}/onboarding/sections/${name}`, { method: 'PATCH', headers: auth, body: JSON.stringify(body) });
  }
  for (const a of (await json(`${PARTNER}/agreements`, { headers: auth })).data) {
    await json(`${PARTNER}/agreements/${a.template_id}/accept`, {
      method: 'POST',
      headers: auth,
      body: JSON.stringify({ document_sha256: a.document_sha256 }),
    });
  }
  await json(`${PARTNER}/onboarding/submit`, { method: 'POST', headers: auth });

  // Tijori's review (admin API): start, verify, approve, training, activate.
  const org = (await json(`${PARTNER}/me`, { headers: auth })).organisation.id;
  const token = (await json(`${CONTROL}/admin/token?roles=PARTNER_REVIEWER`)).token;
  const admin = { Authorization: `Bearer ${token}` };
  const base = `${ADMIN}/organisations/${org}`;
  await json(`${base}/review/start`, { method: 'POST', headers: admin });
  const detail = await json(base, { headers: admin });
  for (const v of detail.onboarding.verifications) {
    if (v.status !== 'VERIFIED') {
      await json(`${ADMIN}/verifications/${v.id}`, {
        method: 'PATCH',
        headers: admin,
        body: JSON.stringify({ status: 'VERIFIED', notes: 'Checked in the e2e journey' }),
      });
    }
  }
  await json(`${base}/approve`, { method: 'POST', headers: admin, body: '{}' });
  await json(`${base}/training-attestation`, { method: 'POST', headers: admin });
  expect((await json(`${base}/activate`, { method: 'POST', headers: admin })).status).toBe('ACTIVE');

  // Back in the browser: the full portal is open to the new partner.
  await expect(async () => {
    await page.reload();
    await expect(page.getByRole('button', { name: 'Families', exact: true }).first()).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 30_000 });
});
