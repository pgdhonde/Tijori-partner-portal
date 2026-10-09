import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/core/money.dart';
import 'package:tijori_partner/features/sharing/share_viewer.dart';

import 'support/app_harness.dart';
import 'support/fake_api.dart';

Future<void> open(WidgetTester tester, String text) async {
  final target = find.text(text).first;
  await tester.ensureVisible(target);
  await tester.pump(const Duration(milliseconds: 300));
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<FakePartnerApi> owner(
  WidgetTester tester, {
  void Function(FakePartnerApi api)? setUp,
  List<(String, List<int>)>? saved,
}) async {
  final api = FakePartnerApi(owner: true);
  setUp?.call(api);
  await pumpApp(
    tester,
    api: api,
    extraOverrides: [
      fileSaverProvider.overrideWithValue(
        (name, bytes, _) => saved?.add((name, bytes)),
      ),
    ],
  );
  await signInWithTotp(tester);
  return api;
}

void main() {
  group('money (en-IN)', () {
    test('groups digits the Indian way, from paise', () {
      expect(formatInr(0), '₹0.00');
      expect(formatInr(5), '₹0.05');
      expect(formatInr(99999), '₹999.99');
      expect(formatInr(123456789), '₹12,34,567.89');
      expect(formatInr(10000000000), '₹10,00,00,000.00');
      expect(formatInr(-2000000), '−₹20,000.00');
      expect(formatInr(2500000, paise: false), '₹25,000');
      expect(formatPercent(0.5), '50.0%');
      expect(formatPercent(0.04321), '4.3%');
    });
  });

  group('referrals (T-123)', () {
    testWidgets('funnel, links, copy and QR download', (tester) async {
      final saved = <(String, List<int>)>[];
      String? copied;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        SystemChannels.platform,
        (call) async {
          if (call.method == 'Clipboard.setData') {
            copied = (call.arguments as Map)['text'] as String;
          }
          return null;
        },
      );
      final api = await owner(
        tester,
        saved: saved,
        setUp: (api) {
          api
            ..funnel = {
              'clicks': 40,
              'leads': 0,
              'signups': 8,
              'activations': 5,
              'paid': 2,
              'conversion_rate': 0.05,
            }
            ..addReferral('ref_1', stage: 'PAYMENT', familyName: 'Mehta Family')
            ..addReferral('ref_2', flagged: true);
        },
      );
      await open(tester, 'Referrals');
      expect(find.text('Funnel'), findsOneWidget);
      expect(find.text('40'), findsOneWidget);
      expect(find.text('Conversion from click to paid: 5.0%'), findsOneWidget);
      expect(find.text('1 of 5 links used on your plan.'), findsOneWidget);
      expect(find.text('Mehta Family'), findsOneWidget);
      expect(find.text('Not shared'), findsOneWidget); // link not active
      expect(find.byTooltip('Under review by Tijori'), findsOneWidget);

      await tester.tap(find.byTooltip('Copy link'));
      await tester.pumpAndSettle();
      expect(find.text('Link copied.'), findsOneWidget);
      expect(copied, 'https://tijori.ai/r/K7M2QX9A');

      await tester.tap(find.byTooltip('Download QR code'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('QR code (PNG)').last);
      await tester.pumpAndSettle();
      expect(api.qrDownloads, ['rfl_default.png']);
      expect(saved.single.$1, 'tijori-referral-K7M2QX9A.png');
    });

    testWidgets('a new campaign link, then the tier limit', (tester) async {
      final api = await owner(tester, setUp: (api) => api.linkLimit = 2);
      await open(tester, 'Referrals');
      await open(tester, 'New link');
      await open(tester, 'Campaign');
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Name'),
        'Diwali',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Campaign code'),
        'diwali',
      );
      await open(tester, 'Create link');
      expect(find.text('Link created.'), findsOneWidget);
      expect(api.referralLinks.last['campaign_code'], 'DIWALI');
      expect(find.text('2 of 2 links used on your plan.'), findsOneWidget);

      await open(tester, 'New link');
      await tester.enterText(find.widgetWithText(TextFormField, 'Name'), 'Me');
      await open(tester, 'Create link');
      expect(
        find.textContaining('Your plan has no more referral links'),
        findsOneWidget,
      );
    });

    testWidgets('people without referral access see a denial', (
      tester,
    ) async {
      await signedIn(tester); // an advisor
      await open(tester, 'Referrals');
      expect(find.text('Funnel'), findsNothing);
      expect(find.text('You do not have access'), findsOneWidget);
    });

    testWidgets('marketing assets name Tijori as the platform', (
      tester,
    ) async {
      await owner(tester);
      await open(tester, 'Marketing assets');
      expect(find.text('Approved by Tijori'), findsOneWidget);
      expect(find.text('Family readiness explainer'), findsOneWidget);
    });
  });

  group('revenue (T-123)', () {
    testWidgets('earnings tiles in rupees', (tester) async {
      await owner(
        tester,
        setUp: (api) => api.commissionSummary = {
          ...api.commissionSummary,
          'total_referrals': 8,
          'paid_customers': 2,
          'conversion_rate': 0.25,
          'revenue_generated_minor': 15000000,
          'commission_earned_minor': 3000000,
          'approved_minor': 2000000,
          'pending_minor': 1000000,
        },
      );
      await open(tester, 'Earnings');
      expect(find.bySemanticsLabel(RegExp('^Referred families: 8')), findsOne);
      expect(find.text('₹1,50,000.00'), findsOneWidget);
      expect(find.text('₹20,000.00'), findsOneWidget);
      expect(find.text('25.0%'), findsOneWidget);
      expect(
        find.textContaining('Payouts to your bank account start'),
        findsOneWidget,
      );
    });

    testWidgets('the ledger shows refunds as their own negative line', (
      tester,
    ) async {
      await owner(
        tester,
        setUp: (api) => api
          ..addLedgerEntry('cme_1', status: 'REVERSED')
          ..addLedgerEntry(
            'cme_2',
            entryType: 'REVERSAL',
            amountMinor: -20000,
            status: 'REVERSED',
            sourceType: 'SUBSCRIPTION_REFUNDED',
          )
          ..addLedgerEntry('cme_3', amountMinor: 10000, status: 'APPROVED'),
      );
      await open(tester, 'Commissions');
      expect(find.text('₹200.00'), findsOneWidget);
      expect(find.text('−₹200.00'), findsOneWidget);
      expect(find.text('Reversal (refund) · Refund'), findsOneWidget);
      await tester.tap(find.widgetWithText(ChoiceChip, 'Approved'));
      await tester.pumpAndSettle();
      expect(find.text('₹100.00'), findsOneWidget);
      expect(find.text('₹200.00'), findsNothing);
    });

    testWidgets('dashboard shows money counters in rupees', (tester) async {
      await owner(
        tester,
        setUp: (api) => api.dashboard = {
          ...api.dashboard,
          'counters': {
            'new_referrals_30d': 3,
            'commission_payable_minor': 675000,
          },
        },
      );
      await open(tester, 'Dashboard');
      expect(find.text('New referrals (30 days)'), findsOneWidget);
      expect(find.text('₹6,750'), findsOneWidget);
    });
  });
}
