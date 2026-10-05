/// The signed-in user, from `GET /partner/me`.
///
/// `capabilities` drive what the UI shows; the server re-checks every
/// request regardless (PRIN-06).
class Me {
  const Me({
    required this.id,
    required this.fullName,
    required this.email,
    required this.organisationName,
    required this.organisationStatus,
    required this.roles,
    required this.capabilities,
    required this.sessionId,
    required this.idleTimeout,
    required this.enrolmentRequired,
    this.deviceId,
  });

  factory Me.fromJson(Map<String, dynamic> json) {
    final org = json['organisation'] as Map<String, dynamic>;
    final session = json['session'] as Map<String, dynamic>;
    return Me(
      id: json['id'] as String,
      fullName: json['full_name'] as String,
      email: json['email'] as String,
      organisationName: org['display_name'] as String,
      organisationStatus: org['status'] as String,
      roles: [
        for (final r in json['roles'] as List<dynamic>)
          (r as Map<String, dynamic>)['code'] as String,
      ],
      capabilities: {
        for (final c in json['capabilities'] as List<dynamic>) c as String,
      },
      sessionId: session['id'] as String,
      idleTimeout: Duration(seconds: session['idle_timeout_s'] as int),
      enrolmentRequired: session['mfa_enrolment_required'] as bool,
      deviceId: session['device_id'] as String?,
    );
  }

  final String id;
  final String fullName;
  final String email;
  final String organisationName;
  final String organisationStatus;
  final List<String> roles;
  final Set<String> capabilities;
  final String sessionId;
  final Duration idleTimeout;
  final bool enrolmentRequired;

  /// The signed-in browser; device keys are registered against it.
  final String? deviceId;

  bool can(String capability) => capabilities.contains(capability);
}

class TotpEnrolment {
  const TotpEnrolment({
    required this.factorId,
    required this.secret,
    required this.otpauthUri,
  });

  factory TotpEnrolment.fromJson(Map<String, dynamic> json) => TotpEnrolment(
    factorId: json['factor_id'] as String,
    secret: json['secret'] as String,
    otpauthUri: json['otpauth_uri'] as String,
  );

  final String factorId;
  final String secret;
  final String otpauthUri;

  /// The secret in groups of four, easier to type into an authenticator app.
  String get groupedSecret {
    final buffer = StringBuffer();
    for (var i = 0; i < secret.length; i++) {
      if (i > 0 && i % 4 == 0) buffer.write(' ');
      buffer.write(secret[i]);
    }
    return buffer.toString();
  }
}

class SessionInfo {
  const SessionInfo({
    required this.id,
    required this.deviceLabel,
    required this.ipPrefix,
    required this.createdAt,
    required this.lastSeenAt,
    required this.current,
  });

  factory SessionInfo.fromJson(Map<String, dynamic> json) => SessionInfo(
    id: json['id'] as String,
    deviceLabel: json['device_label'] as String? ?? 'Unknown device',
    ipPrefix: json['ip_prefix'] as String?,
    createdAt: DateTime.parse(json['created_at'] as String).toLocal(),
    lastSeenAt: DateTime.parse(json['last_seen_at'] as String).toLocal(),
    current: json['current'] as bool,
  );

  final String id;
  final String deviceLabel;
  final String? ipPrefix;
  final DateTime createdAt;
  final DateTime lastSeenAt;
  final bool current;
}
