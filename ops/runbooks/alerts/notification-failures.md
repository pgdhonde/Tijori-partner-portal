# Notification delivery failures

**Alert:** `NotificationDeliveryFailures` (ticket). More than 10 notifications on one channel failed
for good in an hour, meaning they reached `MAX_ATTEMPTS`.

## Steps

1. Check the email provider's status page (SES), and the spread of `last_error`:

   ```sql
   SELECT last_error, count(*) FROM partner_notification_deliveries
   WHERE status = 'FAILED' AND created_at > now() - interval '1 day' GROUP BY 1;
   ```

   - `RECIPIENT_INACTIVE` is expected: offboarded users do not get notifications.
   - Anything else is a provider or configuration fault.
2. Fix suppression-list, bounce or sending-quota problems in the SES console.
3. In-app notifications are not affected. Security notifications (a new device key, revoked access)
   are always on in-app, so partners still see them.
