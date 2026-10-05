import 'package:flutter/painting.dart';

/// Colour tokens (design §19.4). Every text/background pair used by the
/// components is checked for WCAG AA contrast in `test/design_system/`.
abstract final class TjColors {
  static const primary = Color(0xFF1D4ED8);
  static const primaryStrong = Color(0xFF1E3A8A);
  static const ink = Color(0xFF0F172A);
  static const inkMuted = Color(0xFF475569);
  static const surface = Color(0xFFFFFFFF);
  static const surfaceAlt = Color(0xFFF6F8FB);
  static const border = Color(0xFFDCE3EC);
  static const success = Color(0xFF166534);
  static const warning = Color(0xFF92400E);
  static const danger = Color(0xFFB91C1C);
  static const Color info = primary;
  static const Color neutral = inkMuted;
}

/// Status tones. A chip or alert always shows text and an icon as well as
/// colour (REQ-UX-005).
enum TjTone {
  neutral(TjColors.neutral, Color(0xFFF1F5F9)),
  info(TjColors.info, Color(0xFFEFF4FF)),
  success(TjColors.success, Color(0xFFECFDF3)),
  warning(TjColors.warning, Color(0xFFFFF7E6)),
  danger(TjColors.danger, Color(0xFFFEF2F2));

  const TjTone(this.foreground, this.background);

  final Color foreground;
  final Color background;
}

/// 4-point spacing scale.
abstract final class TjSpace {
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
  static const double xxl = 32;
  static const double pageGutterDesktop = 32;
  static const double pageGutterMobile = 16;
}

abstract final class TjRadius {
  static const double sm = 6;
  static const double md = 8;
  static const double lg = 12;
}

/// Minimum interactive sizes (REQ-UX-002).
abstract final class TjSize {
  static const double minTarget = 44;
  static const double buttonHeight = 48;
  static const double tableRowComfortable = 52;
  static const double tableRowCompact = 44;
}

/// Layout breakpoints (REQ-UX-007): desktop-first, usable down to mobile.
abstract final class TjBreakpoint {
  static const double desktop = 1280;
  static const double tablet = 768;
}

/// Motion is limited to short state changes (REQ-UX-003).
abstract final class TjMotion {
  static const Duration short = Duration(milliseconds: 150);
}
