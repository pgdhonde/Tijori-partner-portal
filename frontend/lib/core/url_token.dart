import 'package:tijori_partner/core/api/browser_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/api/browser_web.dart'
    as platform;

/// Reads `token=...` from the URL fragment of an emailed link and removes
/// it from the address bar. Returns null when there is none.
String? takeFragmentToken() {
  final fragment = platform.urlFragment();
  if (fragment == null) return null;
  final token = Uri.splitQueryString(fragment)['token'];
  platform.clearUrlFragment();
  return token;
}
