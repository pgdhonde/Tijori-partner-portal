import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// An approved piece of collateral, published by Tijori.
class MarketingAsset {
  const MarketingAsset(this.title, this.description, this.format, this.url);
  final String title;
  final String description;
  final String format;
  final String url;
}

/// The approved collateral (T-123). Static and managed by Tijori: partners
/// share these as they are, so every piece names Tijori as the platform and
/// data custodian and links to its privacy notice (REQ-REF-007).
const marketingAssets = [
  MarketingAsset(
    'Family readiness explainer',
    'A one-page introduction to Tijori for families, with space for your '
        'referral QR code.',
    'PDF, A4',
    'https://tijori.ai/partners/assets/family-readiness-explainer.pdf',
  ),
  MarketingAsset(
    'WhatsApp and email message',
    'Short approved text introducing Tijori. Add your referral link at the '
        'end.',
    'Text',
    'https://tijori.ai/partners/assets/introduction-message.txt',
  ),
  MarketingAsset(
    'Social media card',
    'Square image for LinkedIn, Instagram or Facebook posts.',
    'PNG, 1080 × 1080',
    'https://tijori.ai/partners/assets/social-card.png',
  ),
  MarketingAsset(
    'Office poster',
    'For your reception or meeting room, with a space for your QR code.',
    'PDF, A3',
    'https://tijori.ai/partners/assets/office-poster.pdf',
  ),
];

class MarketingAssetsScreen extends StatelessWidget {
  const MarketingAssetsScreen({super.key});

  @override
  Widget build(BuildContext context) => ListView(
    padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
    children: [
      Text(
        'Marketing assets',
        style: Theme.of(context).textTheme.headlineSmall,
      ),
      const SizedBox(height: TjSpace.md),
      const TjAlert(
        'Use these materials as they are. Each one identifies Tijori as the '
        'platform that holds families’ information, and links to Tijori’s '
        'privacy notice. Please do not edit them or make your own versions.',
        tone: TjTone.info,
        title: 'Approved by Tijori',
      ),
      const SizedBox(height: TjSpace.lg),
      for (final asset in marketingAssets)
        Padding(
          padding: const EdgeInsets.only(bottom: TjSpace.md),
          child: TjCard(
            title: asset.title,
            actions: [
              IconButton(
                tooltip: 'Copy download link for ${asset.title}',
                icon: const Icon(Icons.link),
                onPressed: () async {
                  await Clipboard.setData(ClipboardData(text: asset.url));
                  if (context.mounted) showTjToast(context, 'Link copied.');
                },
              ),
            ],
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(asset.description),
                const SizedBox(height: TjSpace.xs),
                Text(
                  asset.format,
                  style: const TextStyle(color: TjColors.inkMuted),
                ),
              ],
            ),
          ),
        ),
    ],
  );
}
