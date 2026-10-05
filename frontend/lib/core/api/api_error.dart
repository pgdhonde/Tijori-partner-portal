import 'dart:convert';

/// A field-level validation error returned by the API.
class FieldError {
  const FieldError({
    required this.field,
    required this.code,
    required this.message,
  });

  final String field;
  final String code;
  final String message;
}

/// An RFC 9457 problem response, mapped from the API's error codes
/// (design §13.2).
class ApiError implements Exception {
  const ApiError({
    required this.status,
    required this.code,
    required this.title,
    this.fieldErrors = const [],
    this.retryAfterSeconds,
  });

  factory ApiError.fromResponse(
    int status,
    String body, {
    String? retryAfter,
  }) {
    try {
      final decoded = jsonDecode(body);
      if (decoded is Map<String, dynamic>) {
        final errors = (decoded['errors'] as List<dynamic>? ?? const [])
            .whereType<Map<String, dynamic>>()
            .map(
              (e) => FieldError(
                field: '${e['field']}',
                code: '${e['code']}',
                message: '${e['message']}',
              ),
            )
            .toList();
        return ApiError(
          status: status,
          code: '${decoded['code'] ?? 'UNKNOWN'}',
          title: '${decoded['title'] ?? 'Something went wrong.'}',
          fieldErrors: errors,
          retryAfterSeconds: int.tryParse(retryAfter ?? ''),
        );
      }
    } on FormatException {
      // Not JSON (e.g. an edge error page): fall through to a generic error.
    }
    return ApiError(
      status: status,
      code: status >= 500 ? 'SERVICE_UNAVAILABLE' : 'UNKNOWN',
      title: 'Something went wrong. Please try again.',
    );
  }

  /// Network failure before any response.
  static const offline = ApiError(
    status: 0,
    code: 'NETWORK',
    title: 'Cannot reach Tijori. Check your connection and try again.',
  );

  final int status;
  final String code;
  final String title;
  final List<FieldError> fieldErrors;
  final int? retryAfterSeconds;

  bool get isSessionEnded =>
      code == 'AUTH_SESSION_EXPIRED' ||
      code == 'AUTH_SESSION_REVOKED' ||
      code == 'AUTH_REQUIRED';

  String? messageFor(String field) {
    for (final e in fieldErrors) {
      if (e.field == field) return e.message;
    }
    return null;
  }

  @override
  String toString() => 'ApiError($status $code)';
}
