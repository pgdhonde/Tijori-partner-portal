import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/api/browser_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/api/browser_web.dart'
    as platform;
import 'package:tijori_partner/core/env.dart';

typedef CookieReader = String? Function(String name);

/// A successful response: its JSON body and the ETag of the resource (if
/// any), which must be echoed in If-Match to change it (design §13.1).
class ApiResult {
  const ApiResult(this.json, {this.etag});
  final Map<String, dynamic> json;
  final String? etag;
}

/// HTTP client for the partner API.
///
/// Security rules (design §19.2):
/// * the access token lives only in memory, never in browser storage;
/// * refresh uses the HttpOnly cookie plus the CSRF double-submit header;
/// * one refresh at a time (single flight); a failed refresh ends the
///   session.
class ApiClient {
  ApiClient({
    http.Client? httpClient,
    String? baseUrl,
    CookieReader? cookieReader,
  }) : _http = httpClient ?? platform.createHttpClient(),
       _base = baseUrl ?? Env.apiBaseUrl,
       _readCookie = cookieReader ?? platform.readCookie;

  static const csrfCookie = 'tj_csrf';
  static const _prefix = '/api/v1/partner';
  static const _publicPrefix = '/api/v1/public';

  final http.Client _http;
  final String _base;
  final CookieReader _readCookie;

  String? _accessToken;
  Future<bool>? _refreshing;

  /// Called when the session can no longer be refreshed.
  void Function()? onSessionEnded;

  bool get hasAccessToken => _accessToken != null;

  // ignore: use_setters_to_change_properties - explicit name reads better.
  void setAccessToken(String? token) => _accessToken = token;

  /// For the live event stream (fetch-streaming, design §14.4): the URL and
  /// the bearer header. The token still never leaves memory.
  Uri streamUri(String path) => _uri(path);
  Map<String, String> streamHeaders() => {
    'Accept': 'text/event-stream',
    if (_accessToken != null) 'Authorization': 'Bearer $_accessToken',
  };

  Uri _uri(String path, {bool public = false}) =>
      Uri.parse('$_base${public ? _publicPrefix : _prefix}$path');

  Map<String, String> _headers({bool auth = true}) => {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
    if (auth && _accessToken != null) 'Authorization': 'Bearer $_accessToken',
  };

  Future<Map<String, dynamic>> get(String path) =>
      _send('GET', path).then(_json);

  Future<Map<String, dynamic>> post(
    String path, {
    Object? body,
    bool auth = true,
  }) => _send('POST', path, body: body, auth: auth).then(_json);

  Future<void> delete(String path) => _send('DELETE', path);

  /// A binary download (a QR code image), authorised like any other call.
  Future<List<int>> getBytes(String path) async =>
      (await _send('GET', path)).bodyBytes;

  /// Any method, with extra headers (If-Match, Idempotency-Key), returning
  /// the body and ETag.
  Future<ApiResult> request(
    String method,
    String path, {
    Object? body,
    Map<String, String> headers = const {},
  }) async {
    final response = await _send(method, path, body: body, extra: headers);
    return ApiResult(_json(response), etag: response.headers['etag']);
  }

  /// Endpoints under /api/v1/public (no session), e.g. partner applications.
  Future<Map<String, dynamic>> postPublic(String path, {Object? body}) =>
      _send('POST', path, body: body, auth: false, public: true).then(_json);

  /// Refreshes the access token using the HttpOnly cookie. Returns false if
  /// the session is over.
  Future<bool> refresh() => _refreshing ??= _doRefresh().whenComplete(
    () => _refreshing = null,
  );

  Future<bool> _doRefresh() async {
    final csrf = _readCookie(csrfCookie);
    if (csrf == null) return false;
    try {
      final response = await _http.post(
        _uri('/auth/refresh'),
        headers: {..._headers(auth: false), 'X-CSRF-Token': csrf},
      );
      if (response.statusCode != 200) {
        _accessToken = null;
        return false;
      }
      final body = _json(response);
      _accessToken = body['access_token'] as String?;
      return _accessToken != null;
    } on http.ClientException {
      return false;
    }
  }

  Future<void> logout() async {
    final csrf = _readCookie(csrfCookie);
    try {
      await _http.post(
        _uri('/auth/logout'),
        headers: {..._headers(auth: false), 'X-CSRF-Token': ?csrf},
      );
    } on http.ClientException {
      // Logging out locally still clears the in-memory token below.
    } finally {
      _accessToken = null;
    }
  }

  Future<http.Response> _send(
    String method,
    String path, {
    Object? body,
    bool auth = true,
    bool retried = false,
    bool public = false,
    Map<String, String> extra = const {},
  }) async {
    final http.Response response;
    try {
      final request = http.Request(method, _uri(path, public: public))
        ..headers.addAll(_headers(auth: auth))
        ..headers.addAll(extra);
      if (body != null) request.body = jsonEncode(body);
      response = await http.Response.fromStream(await _http.send(request));
    } on http.ClientException {
      throw ApiError.offline;
    }
    if (response.statusCode >= 200 && response.statusCode < 300) {
      return response;
    }
    final error = ApiError.fromResponse(
      response.statusCode,
      response.body,
      retryAfter: response.headers['retry-after'],
    );
    // An expired access token is refreshed once, transparently.
    if (auth && !retried && error.status == 401 && error.isSessionEnded) {
      if (await refresh()) {
        return _send(
          method,
          path,
          body: body,
          auth: auth,
          retried: true,
          extra: extra,
        );
      }
      onSessionEnded?.call();
    }
    throw error;
  }

  static Map<String, dynamic> _json(http.Response response) {
    if (response.body.isEmpty) return const {};
    final decoded = jsonDecode(response.body);
    return decoded is Map<String, dynamic> ? decoded : const {};
  }
}

final apiClientProvider = Provider<ApiClient>((ref) => ApiClient());
