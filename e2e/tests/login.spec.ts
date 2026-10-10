import { expect, test } from '@playwright/test';
import { enterCode, enterCredentials, seedPartner, signIn, totp } from '../fixtures/stack';

// Journey 1: sign in with password and authenticator code (REQ-AUTH-001/002).
test('a partner signs in with MFA and lands on the dashboard', async ({ page }) => {
  const partner = await seedPartner();
  await signIn(page, partner.owner);
  await expect(page.getByRole('button', { name: 'Families', exact: true }).first()).toBeVisible();
});

test('a wrong authenticator code is refused', async ({ page }) => {
  const partner = await seedPartner();
  await enterCredentials(page, partner.owner);
  const right = totp(partner.owner.totp_secret);
  await enterCode(page, ((Number(right) + 1) % 1_000_000).toString().padStart(6, '0'));
  await expect(page.getByText('That code is not right', { exact: false }).first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Dashboard', exact: true })).toHaveCount(0);
});
