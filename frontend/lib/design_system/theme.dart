import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// Self-hosted font family. The production CSP blocks Google-hosted fonts.
const String tjFontFamily = 'Inter';

ThemeData buildTheme() {
  final base = ThemeData(
    useMaterial3: true,
    fontFamily: tjFontFamily,
    colorScheme: ColorScheme.fromSeed(
      seedColor: TjColors.primary,
      primary: TjColors.primary,
      error: TjColors.danger,
    ),
    scaffoldBackgroundColor: TjColors.surface,
  );
  // Body text 16/24 minimum for readability (REQ-UX-002).
  return base.copyWith(
    textTheme: base.textTheme.copyWith(
      bodyLarge: const TextStyle(
        fontSize: 16,
        height: 1.5,
        color: TjColors.ink,
      ),
      bodyMedium: const TextStyle(
        fontSize: 16,
        height: 1.5,
        color: TjColors.ink,
      ),
      headlineSmall: const TextStyle(
        fontSize: 28,
        height: 36 / 28,
        fontWeight: FontWeight.w600,
        color: TjColors.ink,
      ),
      titleLarge: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700),
    ),
  );
}
