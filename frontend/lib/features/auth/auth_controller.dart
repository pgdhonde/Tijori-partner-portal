import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';

/// Where the user is in the sign-in journey (design §6.1).
sealed class AuthState {
  const AuthState();
}

/// Startup: checking whether a refresh cookie still holds a live session.
class AuthRestoring extends AuthState {
  const AuthRestoring();
}

class SignedOut extends AuthState {
  const SignedOut({this.reason});

  /// Why the session ended, shown on the sign-in screen (e.g. idle timeout).
  final String? reason;
}

class MfaRequired extends AuthState {
  const MfaRequired({required this.challengeId, required this.methods});
  final String challengeId;
  final List<String> methods;
}

/// Password accepted, but no MFA factor yet: only enrolment is allowed.
class EnrolmentRequired extends AuthState {
  const EnrolmentRequired({this.recoveryCodes});

  /// Present once TOTP is confirmed, until the user acknowledges them.
  final List<String>? recoveryCodes;
}

class SignedIn extends AuthState {
  const SignedIn(this.me);
  final Me me;
}

class AuthController extends Notifier<AuthState> {
  late ApiClient _api;

  @override
  AuthState build() {
    _api = ref.watch(apiClientProvider)
      ..onSessionEnded = () => state = const SignedOut(
        reason: 'Your session ended. Please sign in again.',
      );
    return const AuthRestoring();
  }

  /// On startup, resume an existing session from the refresh cookie.
  Future<void> restore() async {
    if (await _api.refresh()) {
      await _loadMe();
    } else {
      state = const SignedOut();
    }
  }

  Future<void> login(String email, String password) async {
    final body = await _api.post(
      '/auth/login',
      body: {'email': email, 'password': password},
      auth: false,
    );
    if (body['mfa_required'] == true) {
      state = MfaRequired(
        challengeId: body['challenge_id'] as String,
        methods: [for (final m in body['methods'] as List<dynamic>) '$m'],
      );
      return;
    }
    _api.setAccessToken(body['access_token'] as String?);
    state = const EnrolmentRequired();
  }

  Future<void> verifyMfa(String code, {String method = 'TOTP'}) async {
    final current = state;
    if (current is! MfaRequired) return;
    final body = await _api.post(
      '/auth/mfa/verify',
      body: {
        'challenge_id': current.challengeId,
        'method': method,
        'code': code,
      },
      auth: false,
    );
    _api.setAccessToken(body['access_token'] as String?);
    await _loadMe();
  }

  Future<TotpEnrolment> startEnrolment() async =>
      TotpEnrolment.fromJson(await _api.post('/auth/mfa/totp/enroll'));

  Future<void> confirmEnrolment(String factorId, String code) async {
    final body = await _api.post(
      '/auth/mfa/totp/confirm',
      body: {'factor_id': factorId, 'code': code},
    );
    state = EnrolmentRequired(
      recoveryCodes: [
        for (final c in body['recovery_codes'] as List<dynamic>) '$c',
      ],
    );
  }

  /// The user confirmed they saved their recovery codes.
  Future<void> finishEnrolment() => _loadMe();

  /// Re-reads `/me`, e.g. after the organisation's status changed.
  Future<void> reloadMe() => _loadMe();

  Future<void> logout({String? reason}) async {
    await _api.logout();
    state = SignedOut(reason: reason);
  }

  Future<List<SessionInfo>> sessions() async {
    final body = await _api.get('/auth/sessions');
    return [
      for (final s in body['data'] as List<dynamic>)
        SessionInfo.fromJson(s as Map<String, dynamic>),
    ];
  }

  Future<void> revokeSession(String id) => _api.delete('/auth/sessions/$id');

  Future<void> _loadMe() async {
    final me = Me.fromJson(await _api.get('/me'));
    state = me.enrolmentRequired ? const EnrolmentRequired() : SignedIn(me);
  }
}

final authControllerProvider = NotifierProvider<AuthController, AuthState>(
  AuthController.new,
);
