import { expect, test } from '@playwright/test';
import {
  apiSession,
  familyAccepts,
  familyApproves,
  familyRevokesAll,
  nav,
  seedFamily,
  seedPartner,
  seen,
  signIn,
} from '../fixtures/stack';

// Journey 4 (the zero-knowledge core, REQ-ZK-*, REQ-GRANT-*, REQ-REV-*): the partner's browser
// creates its device key; the partner asks for access; the family approves in its own client,
// which encrypts the document to that browser's public key; the browser fetches and unwraps it;
// the family revokes and the document is gone from the partner's view.
//
// Setup steps the journey is not about (inviting, asking) go through the API.
test('ask, approve, open in the browser, revoke', async ({ page }) => {
  const partner = await seedPartner();
  const contact = `access-${Date.now()}@family.e2e.tijori.ai`;
  const { family_id } = await seedFamily(contact, 'Iyer Family');

  await signIn(page, partner.owner);
  await nav(page, 'Settings');
  await page.getByRole('button', { name: 'Set up this device' }).click();
  await expect(seen(page, 'Status: Active')).toBeVisible(); // a WebCrypto key, never exported

  const api = await apiSession(partner.owner);
  const link = await api('/families/invitations', { display_name: 'Iyer Family', email: contact });
  await familyAccepts(family_id);
  await api('/permissions/request', {
    family_id: link.id,
    items: [{ scope_level: 'CATEGORY', category_code: 'PROPERTY', permission_types: ['VIEW'] }],
    purpose_code: 'READINESS_REVIEW',
    purpose_detail: 'Annual review',
    duration_type: '7D',
    recipients: [partner.owner.id],
  });
  await familyApproves(family_id); // the reference customer seals the document to this browser

  await nav(page, 'Documents');
  const doc = page.getByRole('button', { name: /^PDF Shared/ });
  await expect(doc).toBeVisible();
  await doc.click();
  // The viewer opens only after the device key unwrapped the document key in the browser.
  await expect(seen(page, 'Shared document')).toBeVisible();
  await expect(async () => {
    const released = await api('/audit?action=share.key_released');
    expect(released.data.length).toBeGreaterThan(0);
  }).toPass({ timeout: 15_000 });
  await page.getByRole('button', { name: 'Close' }).click();

  // The family revokes: the partner's list no longer offers the document.
  expect((await familyRevokesAll(family_id)).revoked).toBeGreaterThan(0);
  const after = await api('/documents/shared');
  expect(after.data).toEqual([]); // the server no longer offers it
  // The live access.revoked event removes it from the open screen, without a reload.
  await expect(page.getByRole('button', { name: /^PDF Shared/ })).toHaveCount(0, { timeout: 30_000 });
  await expect(seen(page, 'Nothing shared with you yet')).toBeVisible();
  const mine = await api('/permissions/mine');
  expect(mine.data.every((g: { status: string }) => g.status !== 'ACTIVE')).toBe(true);
});
