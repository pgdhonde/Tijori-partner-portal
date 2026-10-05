import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_models.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';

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
    return Padding(
      padding: const EdgeInsets.all(32),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Security', style: theme.textTheme.headlineSmall),
          const SizedBox(height: 8),
          Text(
            'Devices currently signed in to your account. If you do not '
            'recognise one, sign it out and change your password.',
            style: theme.textTheme.bodyLarge?.copyWith(
              color: TjColors.inkMuted,
            ),
          ),
          const SizedBox(height: 24),
          if (_error != null) ErrorBanner(errorMessage(_error!)),
          Expanded(
            child: FutureBuilder<List<SessionInfo>>(
              future: _sessions,
              builder: (context, snapshot) {
                if (snapshot.hasError) {
                  return ErrorBanner(errorMessage(snapshot.error!));
                }
                if (!snapshot.hasData) {
                  return const Center(child: CircularProgressIndicator());
                }
                final sessions = snapshot.data!;
                if (sessions.isEmpty) {
                  return const Text('No active sessions.');
                }
                return ListView.separated(
                  itemCount: sessions.length,
                  separatorBuilder: (_, _) => const Divider(height: 1),
                  itemBuilder: (context, i) => _SessionTile(
                    session: sessions[i],
                    onRevoke: () => _revoke(sessions[i]),
                  ),
                );
              },
            ),
          ),
        ],
      ),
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
