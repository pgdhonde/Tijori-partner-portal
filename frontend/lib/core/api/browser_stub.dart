import 'package:http/http.dart' as http;

/// Non-web fallback (unit and widget tests on the Dart VM).
http.Client createHttpClient() => http.Client();

String? readCookie(String name) => null;

String? urlFragment() => null;

void clearUrlFragment() {}

void saveBytes(String filename, List<int> bytes, String mediaType) {}

void openDownload(String url) {}
