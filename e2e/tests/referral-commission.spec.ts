import { expect, test } from '@playwright/test';
import { nav, referredCustomerPays, runJob, seedPartner, seen, signIn } from '../fixtures/stack';

// Journey 6: a referral turns into a commission (REQ-REF-002/003, REQ-COMM-002/005).
// Click at the edge -> signup -> first payment -> ledger entry, shown in rupees.
test('a referred family that pays earns a commission', async ({ page }) => {
  const partner = await seedPartner();
  await referredCustomerPays(partner.referral_code);
  await runJob('dashboard.refresh_counters'); // nudge the worker; accrual itself is event-driven

  await signIn(page, partner.owner);
  await nav(page, 'Referrals');
  await expect(seen(page, partner.referral_code)).toBeVisible();
  await expect(seen(page, 'Paid')).toBeVisible(); // the referral reached payment

  await nav(page, 'Commissions');
  // 20% of the ₹1,000 net of tax (the default plan's first-year line), pending its 30-day hold.
  await expect(seen(page, '₹200.00')).toBeVisible();
  await expect(seen(page, 'Pending')).toBeVisible();
});
