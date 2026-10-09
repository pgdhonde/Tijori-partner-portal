import 'dart:js_interop';
import 'dart:typed_data';

import 'package:http/browser_client.dart';
import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

/// Browser HTTP client that sends cookies, so the HttpOnly refresh cookie
/// reaches the auth endpoints. The access token is never stored in a cookie.
http.Client createHttpClient() => BrowserClient()..withCredentials = true;

/// Reads a non-HttpOnly cookie (only the CSRF double-submit token is
/// readable; the refresh token cookie is HttpOnly and invisible here).
String? readCookie(String name) {
  final cookies = web.document.cookie.split(';');
  for (final pair in cookies) {
    final index = pair.indexOf('=');
    if (index < 0) continue;
    if (pair.substring(0, index).trim() == name) {
      return Uri.decodeComponent(pair.substring(index + 1).trim());
    }
  }
  return null;
}

/// The URL fragment without '#', e.g. `token=...` from an emailed link.
String? urlFragment() {
  final hash = web.window.location.hash;
  return hash.isEmpty ? null : hash.substring(1);
}

/// Removes the fragment from the address bar, so a one-time token does not
/// linger in history or screenshots.
void clearUrlFragment() {
  final location = web.window.location;
  web.window.history.replaceState(
    null,
    '',
    '${location.pathname}${location.search}',
  );
}

/// Saves decrypted bytes as a file the user downloads (only when the grant
/// allows DOWNLOAD). The object URL is revoked straight after the click.
void saveBytes(String filename, List<int> bytes, String mediaType) {
  final blob = web.Blob(
    [Uint8List.fromList(bytes).toJS].toJS,
    web.BlobPropertyBag(type: mediaType),
  );
  final url = web.URL.createObjectURL(blob);
  web.HTMLAnchorElement()
    ..href = url
    ..download = filename
    ..click();
  web.URL.revokeObjectURL(url);
}

/// Opens a presigned download (an audit export). `noopener` keeps the new tab
/// from reaching back into this one.
void openDownload(String url) {
  web.window.open(url, '_blank', 'noopener');
}
