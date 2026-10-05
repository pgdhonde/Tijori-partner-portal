/// Build-time configuration.
///
/// `API_BASE_URL` is empty in production: the SPA and API share the
/// `partner.tijori.ai` origin. For local development point it at the dev
/// API, e.g. `--dart-define=API_BASE_URL=http://localhost:8100`.
abstract final class Env {
  static const String apiBaseUrl = String.fromEnvironment('API_BASE_URL');
}
