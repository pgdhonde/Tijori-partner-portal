import 'package:tijori_partner/core/prefs/prefs_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/prefs/prefs_web.dart'
    as platform;

/// Small per-browser UI preferences (e.g. saved family filter presets).
///
/// Only UI state goes here: filter values, never family data, tokens or
/// anything sensitive (design §19.2). Storage can be unavailable (private
/// windows), so reads fall back to null and writes are best effort.
String? readPref(String key) => platform.readPref('tj.$key');

void writePref(String key, String value) =>
    platform.writePref('tj.$key', value);
