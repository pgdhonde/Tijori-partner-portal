import { expect, test } from '@playwright/test';
import { familyAccepts, nav, seedFamily, seedPartner, signIn, typeInto } from '../fixtures/stack';

// Journey 3: invite a family, the family accepts in the Tijori app, the partner sees the family
// (REQ-LINK-001/003, REQ-FAM-001). Only what the family shared appears.
test('a partner invites a family that accepts, and the family appears', async ({ page }) => {
  const partner = await seedPartner();
  const contact = `family-${Date.now()}@family.e2e.tijori.ai`;
  const { family_id } = await seedFamily(contact, 'Mehta Family');

  await signIn(page, partner.owner);
  await nav(page, 'Families');
  await expect(page.getByText('No families yet')).toBeVisible();
  await page.getByRole('button', { name: 'Invite a family' }).first().click();
  const dialog = page.getByRole('alertdialog');
  await typeInto(page, dialog.getByRole('textbox', { name: 'Family name' }), 'Mehta Family');
  await typeInto(page, dialog.getByRole('textbox', { name: 'Email or mobile number' }), contact);
  await dialog.getByRole('button', { name: 'Send invitation' }).click();
  await expect(dialog).toHaveCount(0);

  // The family accepts in the Tijori app (the customer API, through the stack's control API).
  await familyAccepts(family_id);

  // The list updates from the projection the worker builds.
  await expect(async () => {
    await page.reload();
    await page.evaluate(() => (document.querySelector('flt-semantics-placeholder') as HTMLElement | null)?.click());
    await nav(page, 'Families');
    await expect(page.getByText('Mehta Family').first()).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 30_000 });
  await page.getByText('Mehta Family').first().click();
  await expect(page.getByRole('button', { name: 'Readiness' }).first()).toBeVisible();
});
