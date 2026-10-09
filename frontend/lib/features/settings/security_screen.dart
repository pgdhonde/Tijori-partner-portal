import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/devices/devices_card.dart';
import 'package:tijori_partner/features/notifications/preferences_card.dart';

/// Settings › Security: active sessions with revoke (REQ-AUTH-015).
class SecurityScreen extends ConsumerStatefulWidget {
  const SecurityScreen({super.key});

  @override
  ConsumerState<SecurityScreen> createState() => _SecurityScreenState();
}

class _SecurityScreenState extends ConsumerState<SecurityScreen> {
  late Future<List<SessionInfo>> _sessions = _load();
  Object? _error;

  Future<List<SessionInfo>> _load() =>
      ref.read(authControllerProvider.notifier).sessions();

  Future<void> _revoke(SessionInfo session) async {
    try {
      await ref.read(authControllerProvider.notifier).revokeSession(session.id);
      setState(() {
        _error = null;
        _sessions = _load();
      });
    } on ApiError catch (e) {
      setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final auth = ref.watch(authControllerProvider);
    return ListView(
      padding: const EdgeInsets.all(32),
      children: [
        Text('Security', style: theme.textTheme.headlineSmall),
        const SizedBox(height: 8),
        Text(
          'Devices currently signed in to your account. If you do not '
          'recognise one, sign it out and change your password.',
          style: theme.textTheme.bodyLarge?.copyWith(color: TjColors.inkMuted),
        ),
        const SizedBox(height: 24),
        if (_error != null) ErrorBanner(errorMessage(_error!)),
        FutureBuilder<List<SessionInfo>>(
          future: _sessions,
          builder: (context, snapshot) {
            if (snapshot.hasError) {
              return ErrorBanner(errorMessage(snapshot.error!));
            }
            if (!snapshot.hasData) {
              return const Center(child: CircularProgressIndicator());
            }
            final sessions = snapshot.data!;
            if (sessions.isEmpty) return const Text('No active sessions.');
            return Column(
              children: [
                for (final (i, session) in sessions.indexed) ...[
                  if (i > 0) const Divider(height: 1),
                  _SessionTile(
                    session: session,
                    onRevoke: () => _revoke(session),
                  ),
                ],
              ],
            );
          },
        ),
        if (auth is SignedIn) ...[
          const SizedBox(height: 32),
          DevicesCard(me: auth.me),
          const SizedBox(height: 32),
          const NotificationPreferencesCard(),
        ],
      ],
    );
  }
}

class _SessionTile extends StatelessWidget {
  const _SessionTile({required this.session, required this.onRevoke});

  final SessionInfo session;
  final VoidCallback onRevoke;

  @override
  Widget build(BuildContext context) {
    final localizations = MaterialLocalizations.of(context);
    final at = session.lastSeenAt;
    final time = localizations.formatTimeOfDay(TimeOfDay.fromDateTime(at));
    final seen = '${localizations.formatMediumDate(at)} $time';
    return ListTile(
      minTileHeight: 64,
      leading: const Icon(Icons.devices_outlined),
      title: Text(session.deviceLabel),
      subtitle: Text(
        [
          'Last active $seen',
          if (session.ipPrefix != null) 'Network ${session.ipPrefix}',
        ].join(' · '),
      ),
      trailing: session.current
          ? const Chip(label: Text('This device'))
          : OutlinedButton(onPressed: onRevoke, child: const Text('Sign out')),
    );
  }
}
