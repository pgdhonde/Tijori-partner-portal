import 'package:tijori_partner/core/api/browser_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/api/browser_web.dart'
    as platform;

String? _launchToken;

/// Takes `token=...` out of the URL the app was opened with. Called once in
/// `main()`, before the router runs: the router's start-up redirects rewrite
/// the URL and would otherwise drop the fragment before the emailed-link
/// screen reads it ("This link does not work" on every invitation).
void captureLaunchToken() {
  _launchToken = _readAndClear();
}

/// The one-time token of an emailed link (invitation, password reset), or
/// null when there is none. Each token is handed out once.
String? takeFragmentToken() {
  final token = _launchToken ?? _readAndClear();
  _launchToken = null;
  return token;
}

/// Reads `token=...` from the URL fragment and removes it from the address
/// bar, so the one-time token does not linger in history or screenshots.
String? _readAndClear() {
  final fragment = platform.urlFragment();
  if (fragment == null) return null;
  final token = Uri.splitQueryString(fragment)['token'];
  platform.clearUrlFragment();
  return token;
}
