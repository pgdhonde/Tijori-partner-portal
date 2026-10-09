import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/notifications/notifications.dart';

/// Settings › Notifications (T-111, REQ-NOTIF-004): per-event in-app and
/// email choices. Security notifications are shown locked on.
class NotificationPreferencesCard extends ConsumerStatefulWidget {
  const NotificationPreferencesCard({super.key});

  @override
  ConsumerState<NotificationPreferencesCard> createState() =>
      _NotificationPreferencesCardState();
}

class _NotificationPreferencesCardState
    extends ConsumerState<NotificationPreferencesCard> {
  List<NotificationPreference>? _prefs;
  Object? _error;

  NotificationsApi get _api => ref.read(notificationsApiProvider);

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    try {
      final prefs = await _api.preferences();
      if (mounted) setState(() => _prefs = prefs);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _set(
    NotificationPreference p, {
    bool? inApp,
    bool? email,
  }) async {
    final next = NotificationPreference(
      p.eventType,
      inApp: inApp ?? p.inApp,
      email: email ?? p.email,
      locked: false,
    );
    final before = _prefs!;
    setState(() {
      _prefs = [for (final x in before) x.eventType == p.eventType ? next : x];
    });
    try {
      final saved = await _api.savePreferences([next]);
      if (mounted) setState(() => _prefs = saved);
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() => _prefs = before);
      showTjToast(context, errorMessage(e), tone: TjTone.danger);
    }
  }

  @override
  Widget build(BuildContext context) {
    final prefs = _prefs;
    return TjCard(
      title: 'Notifications',
      child: _error != null
          ? TjAlert(errorMessage(_error!))
          : prefs == null
          ? const Center(child: CircularProgressIndicator())
          : Table(
              columnWidths: const {
                0: FlexColumnWidth(),
                1: IntrinsicColumnWidth(),
                2: IntrinsicColumnWidth(),
              },
              defaultVerticalAlignment: TableCellVerticalAlignment.middle,
              children: [
                const TableRow(
                  children: [
                    SizedBox.shrink(),
                    Padding(
                      padding: EdgeInsets.all(TjSpace.sm),
                      child: Text('In app'),
                    ),
                    Padding(
                      padding: EdgeInsets.all(TjSpace.sm),
                      child: Text('Email'),
                    ),
                  ],
                ),
                for (final p in prefs)
                  TableRow(
                    children: [
                      Text(
                        p.locked
                            ? '${preferenceLabels[p.eventType] ?? p.eventType}'
                                  ' (always on, for your security)'
                            : preferenceLabels[p.eventType] ?? p.eventType,
                      ),
                      Switch(
                        value: p.inApp,
                        onChanged: p.locked ? null : (v) => _set(p, inApp: v),
                      ),
                      Switch(
                        value: p.email,
                        onChanged: p.locked ? null : (v) => _set(p, email: v),
                      ),
                    ],
                  ),
              ],
            ),
    );
  }
}
