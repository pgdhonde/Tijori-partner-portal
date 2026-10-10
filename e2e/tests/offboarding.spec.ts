import { expect, test } from '@playwright/test';
import { nav, openApp, seedPartner, seen, signIn, typeInto } from '../fixtures/stack';

// Journey 5: offboarding a team member (REQ-OFF-001/002): they lose access at once and stay in
// the list as a former member.
test('an owner offboards an advisor, who can no longer sign in', async ({ page, browser }) => {
  const partner = await seedPartner();
  await signIn(page, partner.owner);
  await nav(page, 'Team');
  await expect(seen(page, partner.advisor.email)).toBeVisible();
  await page.getByRole('button', { name: 'Offboard' }).first().click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Offboard' }).click();
  await expect(seen(page, 'was offboarded')).toBeVisible();
  await expect(seen(page, 'Former member')).toBeVisible();

  // The advisor's next sign-in is refused at the password step.
  const other = await browser.newPage();
  await openApp(other, '/');
  await typeInto(other, other.getByRole('textbox', { name: 'Work email' }), partner.advisor.email);
  await typeInto(other, other.getByRole('textbox', { name: 'Password' }), partner.advisor.password);
  await other.getByRole('button', { name: 'Continue' }).click();
  await expect(other.getByRole('button', { name: 'Verify' })).toHaveCount(0);
  await expect(other.getByRole('button', { name: 'Continue' })).toBeVisible();
  await other.close();
});
