import 'dart:math' as math;
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// WCAG 2.2 relative luminance and contrast ratio.
double _luminance(Color c) {
  double channel(double v) =>
      v <= 0.03928 ? v / 12.92 : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
}

double contrast(Color a, Color b) {
  final la = _luminance(a);
  final lb = _luminance(b);
  return (math.max(la, lb) + 0.05) / (math.min(la, lb) + 0.05);
}

void main() {
  const aa = 4.5; // REQ-UX-002: body text AA

  test('text tokens meet AA on both surfaces', () {
    for (final text in [
      TjColors.ink,
      TjColors.inkMuted,
      TjColors.primary,
      TjColors.primaryStrong,
      TjColors.danger,
      TjColors.success,
      TjColors.warning,
    ]) {
      for (final surface in [TjColors.surface, TjColors.surfaceAlt]) {
        expect(
          contrast(text, surface),
          greaterThanOrEqualTo(aa),
          reason: '$text on $surface',
        );
      }
    }
  });

  test('every status tone is readable on its own tint', () {
    for (final tone in TjTone.values) {
      expect(
        contrast(tone.foreground, tone.background),
        greaterThanOrEqualTo(aa),
        reason: tone.name,
      );
    }
  });

  test('white button labels meet AA on filled buttons', () {
    for (final fill in [TjColors.primary, TjColors.danger, TjColors.ink]) {
      expect(contrast(TjColors.surface, fill), greaterThanOrEqualTo(aa));
    }
  });

  test('the contrast function matches known WCAG values', () {
    expect(
      contrast(const Color(0xFF000000), const Color(0xFFFFFFFF)),
      closeTo(21, 0.01),
    );
    expect(
      contrast(const Color(0xFF777777), const Color(0xFFFFFFFF)),
      closeTo(4.48, 0.01),
    );
  });
}
