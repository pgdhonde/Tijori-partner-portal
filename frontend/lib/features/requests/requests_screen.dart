import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/requests/request_composer.dart';
import 'package:tijori_partner/features/requests/requests_api.dart';
import 'package:tijori_partner/features/sharing/share_viewer.dart';

const Map<String?, String> _filters = {
  null: 'All',
  'DRAFT': 'Drafts',
  'SENT': 'Sent',
  'SUBMITTED': 'Answered',
  'NEEDS_CLARIFICATION': 'Needs clarification',
  'CLOSED': 'Closed',
};

/// Requests list (T-100). Scoped by the server to the families the user may
/// see; [familyId] narrows it to one family (family detail tab).
class RequestsList extends ConsumerStatefulWidget {
  const RequestsList({this.familyId, this.familyName, super.key});
  final String? familyId;
  final String? familyName;

  @override
  ConsumerState<RequestsList> createState() => _RequestsListState();
}

class _RequestsListState extends ConsumerState<RequestsList> {
  String? _status;
  late Future<List<RequestSummary>> _rows = _load();

  Future<List<RequestSummary>> _load() => ref
      .read(requestsApiProvider)
      .list(status: _status, familyId: widget.familyId);

  void _reload() => setState(() {
    _rows = _load();
  });

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  Future<void> _compose() async {
    // The tab may rebuild while the dialog is open; keep the router.
    final router = GoRouter.of(context);
    final created = await showRequestComposer(
      context,
      familyId: widget.familyId!,
      familyName: widget.familyName ?? 'this family',
    );
    if (created != null) router.go('/requests/${created.id}');
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Wrap(
                spacing: TjSpace.sm,
                children: [
                  for (final f in _filters.entries)
                    ChoiceChip(
                      label: Text(f.value),
                      selected: _status == f.key,
                      onSelected: (_) {
                        _status = f.key;
                        _reload();
                      },
                    ),
                ],
              ),
            ),
            if (widget.familyId != null && _can('request.create'))
              TjButton(
                label: 'New request',
                icon: Icons.add,
                onPressed: _compose,
              ),
          ],
        ),
        const SizedBox(height: TjSpace.md),
        Expanded(
          child: FutureBuilder<List<RequestSummary>>(
            future: _rows,
            builder: (context, snapshot) {
              if (snapshot.hasError) {
                return TjErrorState(
                  message: errorMessage(snapshot.error!),
                  onRetry: _reload,
                );
              }
              final rows = snapshot.data;
              if (rows == null) {
                return const Center(child: CircularProgressIndicator());
              }
              if (rows.isEmpty) {
                return const TjEmptyState(
                  icon: Icons.assignment_outlined,
                  title: 'No requests',
                  message:
                      'Requests you send to families appear here with '
                      'their progress.',
                );
              }
              return ListView.separated(
                itemCount: rows.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (context, i) {
                  final r = rows[i];
                  final due = MaterialLocalizations.of(
                    context,
                  ).formatMediumDate(r.dueAt);
                  return ListTile(
                    title: Text(r.number),
                    subtitle: Text(
                      '${r.itemsDone} of ${r.itemsTotal} items complete · '
                      'due $due',
                    ),
                    trailing: TjStatusChip(
                      kind: StatusKind.request,
                      code: r.status,
                    ),
                    onTap: () => context.go('/requests/${r.id}'),
                  );
                },
              );
            },
          ),
        ),
      ],
    );
  }
}

class RequestsScreen extends StatelessWidget {
  const RequestsScreen({super.key});

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Requests', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: TjSpace.sm),
        const Text(
          'To ask a family for something, open the family and choose '
          'New request.',
        ),
        const SizedBox(height: TjSpace.md),
        const Expanded(child: RequestsList()),
      ],
    ),
  );
}

/// One request: items, answers, review and history (T-100).
class RequestDetailScreen extends ConsumerStatefulWidget {
  const RequestDetailScreen({required this.requestId, super.key});
  final String requestId;

  @override
  ConsumerState<RequestDetailScreen> createState() => _RequestDetailState();
}

class _RequestDetailState extends ConsumerState<RequestDetailScreen> {
  late Future<RequestDetail> _detail = _load();
  final Map<String, String> _decisions = {};
  final Map<String, TextEditingController> _notes = {};
  bool _busy = false;

  RequestsApi get _api => ref.read(requestsApiProvider);
  Future<RequestDetail> _load() => _api.get(widget.requestId);

  @override
  void dispose() {
    for (final c in _notes.values) {
      c.dispose();
    }
    super.dispose();
  }

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  Future<void> _run(
    Future<RequestDetail> Function() action,
    String done,
  ) async {
    setState(() => _busy = true);
    try {
      final next = await action();
      if (!mounted) return;
      setState(() {
        _detail = Future.value(next);
        _decisions.clear();
      });
      showTjToast(context, done);
    } on ApiError catch (e) {
      if (!mounted) return;
      final message = switch (e.code) {
        'CONFLICT_VERSION' =>
          'Someone else changed this request. It has been reloaded.',
        'RATE_LIMITED' =>
          'You have asked this family for access five times today.',
        _ => e.fieldErrors.firstOrNull?.message ?? errorMessage(e),
      };
      showTjToast(context, message, tone: TjTone.danger);
      if (e.code == 'CONFLICT_VERSION') {
        setState(() {
          _detail = _load();
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _review(RequestDetail r) async {
    final comments = {
      for (final e in _decisions.entries)
        if (e.value == 'NEEDS_CLARIFICATION') e.key: _notes[e.key]!.text.trim(),
    };
    if (comments.values.any((c) => c.isEmpty)) {
      showTjToast(
        context,
        'Say what needs clarifying for each questioned item.',
        tone: TjTone.danger,
      );
      return;
    }
    await _run(
      () => _api.review(r.id, Map.of(_decisions), comments: comments),
      'Review saved.',
    );
  }

  Future<void> _comment(RequestDetail r) async {
    final controller = TextEditingController();
    final body = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Add a comment'),
        content: SizedBox(
          width: 420,
          child: TextField(
            controller: controller,
            maxLength: 2000,
            maxLines: 4,
            decoration: const InputDecoration(border: OutlineInputBorder()),
          ),
        ),
        actions: [
          TjButton(
            label: 'Cancel',
            variant: TjButtonVariant.text,
            onPressed: () => Navigator.of(context).pop(),
          ),
          TjButton(
            label: 'Post',
            onPressed: () => Navigator.of(context).pop(controller.text.trim()),
          ),
        ],
      ),
    );
    controller.dispose();
    if (body != null && body.isNotEmpty) {
      await _run(() => _api.comment(r.id, body), 'Comment posted.');
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<RequestDetail>(
      future: _detail,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          final error = snapshot.error;
          if (error is ApiError && error.status == 404) {
            return const TjDeniedState();
          }
          return TjErrorState(
            message: errorMessage(error!),
            onRetry: () => setState(() {
              _detail = _load();
            }),
          );
        }
        final r = snapshot.data;
        if (r == null) return const Center(child: CircularProgressIndicator());
        return _body(context, r);
      },
    );
  }

  Widget _body(BuildContext context, RequestDetail r) {
    final l10n = MaterialLocalizations.of(context);
    final canUpdate = _can('request.update');
    final reviewing =
        _can('request.review') &&
        (r.status == 'SUBMITTED' || r.status == 'REVIEWED');
    final allDone = r.items.every(
      (i) => i.status == 'ACCEPTED' || i.status == 'WAIVED',
    );
    return ListView(
      padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
      children: [
        Row(
          children: [
            IconButton(
              tooltip: 'Back to requests',
              icon: const Icon(Icons.arrow_back),
              onPressed: () => context.go('/requests'),
            ),
            Expanded(
              child: Text(
                r.number,
                style: Theme.of(context).textTheme.headlineSmall,
              ),
            ),
            TjStatusChip(kind: StatusKind.request, code: r.status),
          ],
        ),
        const SizedBox(height: TjSpace.sm),
        Text(
          'Due ${l10n.formatMediumDate(r.dueAt)} · '
          '${r.priority[0]}${r.priority.substring(1).toLowerCase()} priority',
        ),
        if (r.message != null) ...[
          const SizedBox(height: TjSpace.md),
          // Plain text from a partner user: never interpreted as markup.
          TjCard(title: 'Message', child: Text(r.message!)),
        ],
        const SizedBox(height: TjSpace.md),
        TjCard(
          title: 'Items',
          child: Column(
            children: [
              for (final item in r.items) _item(r, item, reviewing),
            ],
          ),
        ),
        const SizedBox(height: TjSpace.md),
        Wrap(
          spacing: TjSpace.sm,
          runSpacing: TjSpace.sm,
          children: [
            if (canUpdate && r.status == 'DRAFT')
              TjButton(
                label: 'Send to family',
                icon: Icons.send,
                busy: _busy,
                onPressed: () => _run(
                  () => _api.send(r.id),
                  'Sent. The family has been asked for access too.',
                ),
              ),
            if (reviewing && _decisions.isNotEmpty)
              TjButton(
                label: 'Save review',
                busy: _busy,
                onPressed: () => _review(r),
              ),
            if (canUpdate &&
                (r.status == 'ACCEPTED' || (r.status == 'REVIEWED' && allDone)))
              TjButton(
                label: 'Close request',
                variant: TjButtonVariant.secondary,
                busy: _busy,
                onPressed: () =>
                    _run(() => _api.close(r.id, r.version), 'Request closed.'),
              ),
            if (canUpdate && !r.isTerminal)
              TjButton(
                label: 'Comment',
                variant: TjButtonVariant.secondary,
                onPressed: () => _comment(r),
              ),
            if (canUpdate &&
                const {
                  'DRAFT',
                  'SENT',
                  'VIEWED',
                  'PARTIALLY_COMPLETED',
                }.contains(r.status))
              TjButton(
                label: 'Cancel request',
                variant: TjButtonVariant.text,
                onPressed: () async {
                  final ok = await showTjConfirm(
                    context,
                    title: 'Cancel this request?',
                    message:
                        'The family will no longer be asked, and an '
                        'unanswered access request is withdrawn.',
                    confirmLabel: 'Cancel request',
                    destructive: true,
                  );
                  if (ok) await _run(() => _api.cancel(r.id), 'Cancelled.');
                },
              ),
          ],
        ),
        if (r.comments.isNotEmpty) ...[
          const SizedBox(height: TjSpace.md),
          TjCard(
            title: 'Conversation',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final c in r.comments)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(c.body),
                    subtitle: Text(
                      '${c.authorName ?? 'Family'} · '
                      '${l10n.formatMediumDate(c.at)}',
                    ),
                  ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _item(RequestDetail r, RequestItem item, bool reviewing) {
    final note = _notes.putIfAbsent(item.id, TextEditingController.new);
    final decision = _decisions[item.id];
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: TjSpace.sm),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                item.kind == 'DOCUMENT'
                    ? Icons.description_outlined
                    : Icons.short_text,
              ),
              const SizedBox(width: TjSpace.sm),
              Expanded(child: Text(item.label)),
              Text(_itemStatus(item.status)),
            ],
          ),
          for (final share in item.shareIds)
            TextButton.icon(
              icon: const Icon(Icons.lock_open_outlined),
              label: const Text('Open answer'),
              onPressed: () => showShareViewer(context, share),
            ),
          if (reviewing &&
              (item.status == 'RESPONDED' || item.status == 'PENDING')) ...[
            Wrap(
              spacing: TjSpace.sm,
              children: [
                for (final d in [
                  if (item.status == 'RESPONDED') ('ACCEPTED', 'Accept'),
                  if (item.status == 'RESPONDED')
                    ('NEEDS_CLARIFICATION', 'Ask to clarify'),
                  ('WAIVED', 'Waive'),
                ])
                  ChoiceChip(
                    label: Text(d.$2),
                    selected: decision == d.$1,
                    onSelected: (on) => setState(
                      () => on
                          ? _decisions[item.id] = d.$1
                          : _decisions.remove(item.id),
                    ),
                  ),
              ],
            ),
            if (decision == 'NEEDS_CLARIFICATION')
              TextField(
                controller: note,
                maxLength: 2000,
                decoration: const InputDecoration(
                  labelText: 'What needs clarifying',
                  border: OutlineInputBorder(),
                ),
              ),
          ],
        ],
      ),
    );
  }
}

String _itemStatus(String code) => switch (code) {
  'PENDING' => 'Waiting',
  'RESPONDED' => 'Answered',
  'ACCEPTED' => 'Accepted',
  'NEEDS_CLARIFICATION' => 'Needs clarification',
  'WAIVED' => 'Waived',
  _ => code,
};
