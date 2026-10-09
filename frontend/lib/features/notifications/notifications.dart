import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/events/live_events.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';

class AppNotification {
  const AppNotification({
    required this.id,
    required this.eventType,
    required this.title,
    required this.body,
    required this.deepLink,
    required this.read,
    required this.createdAt,
  });

  factory AppNotification.fromJson(Map<String, dynamic> json) =>
      AppNotification(
        id: json['id'] as String,
        eventType: json['event_type'] as String,
        title: json['title'] as String,
        body: json['body'] as String,
        deepLink: json['deep_link'] as String,
        read: json['read'] as bool,
        createdAt: DateTime.parse(json['created_at'] as String).toLocal(),
      );

  final String id;
  final String eventType;
  final String title;
  final String body;

  /// A portal route; opening it still requires being signed in.
  final String deepLink;
  final bool read;
  final DateTime createdAt;
}

class NotificationPreference {
  const NotificationPreference(
    this.eventType, {
    required this.inApp,
    required this.email,
    required this.locked,
  });

  factory NotificationPreference.fromJson(Map<String, dynamic> json) =>
      NotificationPreference(
        json['event_type'] as String,
        inApp: json['in_app'] as bool,
        email: json['email'] as bool,
        locked: json['locked'] as bool,
      );

  final String eventType;
  final bool inApp;
  final bool email;

  /// Security notifications cannot be turned off (REQ-NOTIF-004).
  final bool locked;
}

const preferenceLabels = {
  'FAMILY_ASSIGNED': 'A family is assigned to me',
  'CONSENT_APPROVED': 'A family approves my access request',
  'CONSENT_DENIED': 'A family declines my access request',
  'DOCUMENT_RECEIVED': 'A family answers part of a request',
  'REQUEST_COMPLETED': 'A family answers a whole request',
  'TASK_DUE': 'A task is due within 24 hours',
  'TASK_OVERDUE': 'A task is overdue',
  'ACCESS_EXPIRING': 'My access is about to end',
  'ACCESS_REVOKED': 'A family revokes my access',
  'COMMISSION_APPROVED': 'A commission is approved',
  'NEW_DEVICE': 'A new device key is added',
  'SESSION_REVOKED': 'One of my sessions is ended',
};

class NotificationsApi {
  NotificationsApi(this._client);
  final ApiClient _client;

  Future<(List<AppNotification>, int)> list() async {
    final json = await _client.get('/notifications');
    return (
      [
        for (final n in json['data'] as List<dynamic>)
          AppNotification.fromJson(n as Map<String, dynamic>),
      ],
      json['unread'] as int,
    );
  }

  Future<void> markRead({List<String> ids = const [], bool all = false}) =>
      _client.post('/notifications/read', body: {'ids': ids, 'all': all});

  Future<List<NotificationPreference>> preferences() async => [
    for (final p
        in (await _client.get('/notifications/preferences'))['data']
            as List<dynamic>)
      NotificationPreference.fromJson(p as Map<String, dynamic>),
  ];

  Future<List<NotificationPreference>> savePreferences(
    List<NotificationPreference> prefs,
  ) async {
    final result = await _client.request(
      'PUT',
      '/notifications/preferences',
      body: {
        'data': [
          for (final p in prefs)
            if (!p.locked)
              {'event_type': p.eventType, 'in_app': p.inApp, 'email': p.email},
        ],
      },
    );
    return [
      for (final p in result.json['data'] as List<dynamic>)
        NotificationPreference.fromJson(p as Map<String, dynamic>),
    ];
  }
}

final notificationsApiProvider = Provider<NotificationsApi>(
  (ref) => NotificationsApi(ref.watch(apiClientProvider)),
);

@immutable
class NotificationsState {
  const NotificationsState({this.items = const [], this.unread = 0});
  final List<AppNotification> items;
  final int unread;
}

/// The bell: refreshed when a live event arrives, and every 60 s while the
/// stream is down (design §14.4).
class NotificationsController extends Notifier<NotificationsState> {
  Timer? _poll;
  StreamSubscription<LiveEvent>? _sub;

  static const pollEvery = Duration(seconds: 60);

  @override
  NotificationsState build() {
    ref.onDispose(() {
      _poll?.cancel();
      unawaited(_sub?.cancel());
    });
    return const NotificationsState();
  }

  void start() {
    if (_poll != null) return;
    state = const NotificationsState(); // nothing from a previous session
    final live = ref.read(liveEventsProvider);
    _sub = live.events.listen((e) {
      if (e.type == 'notification') unawaited(refresh());
    });
    live.start();
    _poll = Timer.periodic(pollEvery, (_) {
      if (live.polling.value) unawaited(refresh());
    });
    unawaited(refresh());
  }

  void stop() {
    _poll?.cancel();
    _poll = null;
    unawaited(_sub?.cancel());
    _sub = null;
    // No state change here: this runs while the shell is disposed.
    ref.read(liveEventsProvider).stop();
  }

  Future<void> refresh() async {
    try {
      final (items, unread) = await ref.read(notificationsApiProvider).list();
      state = NotificationsState(items: items, unread: unread);
    } on ApiError {
      // Keep the last known list; the next poll or event retries.
    }
  }

  Future<void> markAllRead() async {
    await ref.read(notificationsApiProvider).markRead(all: true);
    await refresh();
  }

  Future<void> open(AppNotification n) async {
    if (!n.read) {
      await ref.read(notificationsApiProvider).markRead(ids: [n.id]);
      await refresh();
    }
  }
}

final notificationsProvider =
    NotifierProvider<NotificationsController, NotificationsState>(
      NotificationsController.new,
    );

/// Bell with the unread count; opens the notification list.
class NotificationBell extends ConsumerWidget {
  const NotificationBell({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final unread = ref.watch(notificationsProvider).unread;
    return IconButton(
      tooltip: unread == 0 ? 'Notifications' : 'Notifications, $unread unread',
      onPressed: () => showDialog<void>(
        context: context,
        builder: (_) => const _NotificationList(),
      ),
      icon: Badge(
        isLabelVisible: unread > 0,
        label: Text(unread > 99 ? '99+' : '$unread'),
        child: const Icon(Icons.notifications_outlined),
      ),
    );
  }
}

class _NotificationList extends ConsumerWidget {
  const _NotificationList();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(notificationsProvider);
    final controller = ref.read(notificationsProvider.notifier);
    final l10n = MaterialLocalizations.of(context);
    return AlertDialog(
      title: Row(
        children: [
          const Expanded(child: Text('Notifications')),
          if (state.unread > 0)
            TextButton(
              onPressed: controller.markAllRead,
              child: const Text('Mark all read'),
            ),
        ],
      ),
      content: SizedBox(
        width: 460,
        height: 480,
        child: state.items.isEmpty
            ? const TjEmptyState(
                icon: Icons.notifications_none,
                title: 'No notifications',
                message:
                    'Approvals, answers, due tasks and access changes '
                    'appear here.',
              )
            : ListView.separated(
                itemCount: state.items.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (context, i) {
                  final n = state.items[i];
                  return ListTile(
                    leading: Icon(
                      n.read ? Icons.circle_outlined : Icons.circle,
                      size: 12,
                      color: n.read ? TjColors.inkMuted : TjColors.info,
                      semanticLabel: n.read ? 'Read' : 'Unread',
                    ),
                    title: Text(
                      n.title,
                      style: TextStyle(
                        fontWeight: n.read ? FontWeight.w400 : FontWeight.w600,
                      ),
                    ),
                    subtitle: Text(
                      '${n.body}\n${l10n.formatMediumDate(n.createdAt)}',
                    ),
                    isThreeLine: true,
                    onTap: () async {
                      final router = GoRouter.of(context);
                      Navigator.of(context).pop();
                      await controller.open(n);
                      router.go(n.deepLink);
                    },
                  );
                },
              ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Close'),
        ),
      ],
    );
  }
}

/// Runs the live channel while the shell is shown: starts notifications and
/// signs the user out when the server ends the session (design §14.4).
class LiveScope extends ConsumerStatefulWidget {
  const LiveScope({
    required this.child,
    required this.onSessionEnded,
    super.key,
  });
  final Widget child;
  final void Function(String reason) onSessionEnded;

  @override
  ConsumerState<LiveScope> createState() => _LiveScopeState();
}

class _LiveScopeState extends ConsumerState<LiveScope> {
  StreamSubscription<LiveEvent>? _sub;
  late final NotificationsController _controller;

  @override
  void initState() {
    super.initState();
    _controller = ref.read(notificationsProvider.notifier);
    _sub = ref.read(liveEventsProvider).events.listen((e) {
      if (e.type == 'session.revoked') {
        widget.onSessionEnded('Your session was ended. Sign in again.');
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _controller.start();
    });
  }

  @override
  void dispose() {
    unawaited(_sub?.cancel());
    _controller.stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
