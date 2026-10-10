import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/events/live_events.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/requests/requests_api.dart';
import 'package:tijori_partner/features/sharing/share_viewer.dart';
import 'package:tijori_partner/features/sharing/sharing_api.dart';

const _mediaLabels = {
  'application/pdf': 'PDF',
  'image/png': 'Image',
  'image/jpeg': 'Image',
  'image/heic': 'Image',
  'text/plain': 'Text',
  'text/csv': 'Spreadsheet (CSV)',
  'application/json': 'Details',
};

/// Documents (T-102): what families shared with the signed-in user, and the
/// document requests sent to them. Names and contents stay encrypted until
/// opened in this browser.
class DocumentsScreen extends ConsumerStatefulWidget {
  const DocumentsScreen({super.key});

  @override
  ConsumerState<DocumentsScreen> createState() => _DocumentsScreenState();
}

class _DocumentsScreenState extends ConsumerState<DocumentsScreen> {
  late Future<List<SharedDocument>> _shared = _loadShared();
  late Future<List<RequestSummary>> _requests = _loadRequests();
  StreamSubscription<LiveEvent>? _revocations;

  @override
  void initState() {
    super.initState();
    // A family's revocation removes its documents from this list at once
    // (REQ-REV-003), not on the next visit.
    _revocations = ref.read(liveEventsProvider).events.listen((e) {
      if (e.type == 'access.revoked' && mounted) {
        setState(() {
          _shared = _loadShared();
        });
      }
    });
  }

  @override
  void dispose() {
    unawaited(_revocations?.cancel());
    super.dispose();
  }

  Future<List<SharedDocument>> _loadShared() =>
      ref.read(sharingApiProvider).sharedDocuments();
  Future<List<RequestSummary>> _loadRequests() async => [
    for (final r in await ref.read(requestsApiProvider).list())
      if (r.kind == 'DOCUMENT') r,
  ];

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Documents', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: TjSpace.md),
          Expanded(
            child: TjTabs(
              tabs: const ['Shared with me', 'Document requests'],
              children: [_sharedList(), _requestList()],
            ),
          ),
        ],
      ),
    );
  }

  Widget _sharedList() => FutureBuilder<List<SharedDocument>>(
    future: _shared,
    builder: (context, snapshot) {
      if (snapshot.hasError) {
        return TjErrorState(
          message: errorMessage(snapshot.error!),
          onRetry: () => setState(() {
            _shared = _loadShared();
          }),
        );
      }
      final rows = snapshot.data;
      if (rows == null) return const Center(child: CircularProgressIndicator());
      if (rows.isEmpty) {
        return const TjEmptyState(
          icon: Icons.lock_outline,
          title: 'Nothing shared with you yet',
          message:
              'When a family approves your request, what they share appears '
              'here until their permission ends.',
        );
      }
      final l10n = MaterialLocalizations.of(context);
      return ListView.separated(
        itemCount: rows.length,
        separatorBuilder: (_, _) => const Divider(height: 1),
        itemBuilder: (context, i) {
          final d = rows[i];
          return ListTile(
            leading: const Icon(Icons.description_outlined),
            title: Text(_mediaLabels[d.mediaType] ?? 'Document'),
            subtitle: Text(
              'Shared ${l10n.formatMediumDate(d.sharedAt)} · '
              'available until ${l10n.formatMediumDate(d.expiresAt)}',
            ),
            trailing: TextButton(
              onPressed: () => context.go('/families/${d.familyId}'),
              child: const Text('Family'),
            ),
            onTap: () async {
              await showShareViewer(context, d.shareId);
              if (mounted) {
                setState(() {
                  _shared = _loadShared();
                });
              }
            },
          );
        },
      );
    },
  );

  Widget _requestList() => FutureBuilder<List<RequestSummary>>(
    future: _requests,
    builder: (context, snapshot) {
      if (snapshot.hasError) {
        return TjErrorState(
          message: errorMessage(snapshot.error!),
          onRetry: () => setState(() {
            _requests = _loadRequests();
          }),
        );
      }
      final rows = snapshot.data;
      if (rows == null) return const Center(child: CircularProgressIndicator());
      if (rows.isEmpty) {
        return const TjEmptyState(
          icon: Icons.assignment_outlined,
          title: 'No document requests',
          message: 'Ask a family for documents from the family page.',
        );
      }
      return ListView(
        children: [
          for (final r in rows)
            ListTile(
              title: Text(r.number),
              subtitle: Text('${r.itemsDone} of ${r.itemsTotal} complete'),
              onTap: () => context.go('/requests/${r.id}'),
            ),
        ],
      );
    },
  );
}
