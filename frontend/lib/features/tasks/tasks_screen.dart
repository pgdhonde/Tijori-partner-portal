import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/tasks/tasks_api.dart';

/// Tasks (T-111): a list and a board, with optimistic status moves that
/// roll back when someone else changed the task first (409).
class TasksView extends ConsumerStatefulWidget {
  const TasksView({this.familyId, this.familyName, this.openTaskId, super.key});

  /// Narrows to one family (family detail tab).
  final String? familyId;
  final String? familyName;

  /// Deep link from a notification: opens that task.
  final String? openTaskId;

  @override
  ConsumerState<TasksView> createState() => _TasksViewState();
}

class _TasksViewState extends ConsumerState<TasksView> {
  List<TaskItem>? _tasks;
  Object? _error;
  bool _board = false;
  bool _mine = true;

  TasksApi get _api => ref.read(tasksApiProvider);

  bool _can(String capability) {
    final auth = ref.read(authControllerProvider);
    return auth is SignedIn && auth.me.can(capability);
  }

  @override
  void initState() {
    super.initState();
    unawaited(_load(open: widget.openTaskId));
  }

  Future<void> _load({String? open}) async {
    try {
      final tasks = await _api.list(
        mine: widget.familyId == null && _mine,
        familyId: widget.familyId,
      );
      if (!mounted) return;
      setState(() {
        _tasks = tasks;
        _error = null;
      });
      if (open != null) {
        final task = await _api.get(open);
        if (mounted) await _details(task);
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  /// Optimistic: the card moves at once; a failure puts it back.
  Future<void> _move(TaskItem task, String status) async {
    final before = _tasks!;
    setState(() {
      _tasks = [
        for (final t in before) t.id == task.id ? t.withStatus(status) : t,
      ];
    });
    try {
      final saved = await _api.update(task, {'status': status});
      if (!mounted) return;
      setState(() {
        _tasks = [for (final t in _tasks!) t.id == saved.id ? saved : t];
      });
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() => _tasks = before);
      showTjToast(
        context,
        e.code == 'CONFLICT_VERSION'
            ? 'Someone else changed this task. It has been reloaded.'
            : e.code == 'CONFLICT_STATE'
            ? 'This task cannot move there from its current status.'
            : errorMessage(e),
        tone: TjTone.danger,
      );
      if (e.code == 'CONFLICT_VERSION') unawaited(_load());
    }
  }

  Future<void> _create() async {
    final created = await showDialog<TaskItem>(
      context: context,
      builder: (_) => _NewTaskDialog(
        familyId: widget.familyId,
        familyName: widget.familyName,
      ),
    );
    if (created != null && mounted) {
      showTjToast(context, 'Task created.');
      await _load();
    }
  }

  Future<void> _details(TaskItem task) => showDialog<void>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(task.title),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (task.description != null) ...[
              Text(task.description!),
              const SizedBox(height: TjSpace.md),
            ],
            Text('Status: ${taskStatusLabels[task.status]}'),
            Text('Owner: ${task.ownerName ?? '—'}'),
            Text(
              'Due: ${MaterialLocalizations.of(context).formatMediumDate(
                task.dueAt,
              )}',
            ),
            if (task.familyName != null) Text('Family: ${task.familyName}'),
          ],
        ),
      ),
      actions: [
        if (task.familyId != null)
          TextButton(
            onPressed: () {
              Navigator.of(context).pop();
              context.go('/families/${task.familyId}');
            },
            child: const Text('Open family'),
          ),
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Close'),
        ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) {
    final tasks = _tasks;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            SegmentedButton<bool>(
              segments: const [
                ButtonSegment(value: false, label: Text('List')),
                ButtonSegment(value: true, label: Text('Board')),
              ],
              selected: {_board},
              onSelectionChanged: (s) => setState(() => _board = s.first),
            ),
            if (widget.familyId == null) ...[
              const SizedBox(width: TjSpace.md),
              FilterChip(
                label: const Text('Only mine'),
                selected: _mine,
                onSelected: (on) {
                  setState(() => _mine = on);
                  unawaited(_load());
                },
              ),
            ],
            const Spacer(),
            if (_can('task.manage'))
              TjButton(label: 'New task', icon: Icons.add, onPressed: _create),
          ],
        ),
        const SizedBox(height: TjSpace.md),
        Expanded(
          child: _error != null
              ? TjErrorState(message: errorMessage(_error!), onRetry: _load)
              : tasks == null
              ? const Center(child: CircularProgressIndicator())
              : tasks.isEmpty
              ? const TjEmptyState(
                  icon: Icons.task_alt_outlined,
                  title: 'No tasks',
                  message: 'Follow-ups you create or are given appear here.',
                )
              : _board
              ? _boardView(tasks)
              : _listView(tasks),
        ),
      ],
    );
  }

  Widget _listView(List<TaskItem> tasks) {
    final l10n = MaterialLocalizations.of(context);
    return ListView.separated(
      itemCount: tasks.length,
      separatorBuilder: (_, _) => const Divider(height: 1),
      itemBuilder: (context, i) {
        final t = tasks[i];
        return ListTile(
          title: Text(t.title),
          subtitle: Text(
            [
              taskStatusLabels[t.status]!,
              if (t.familyName != null) t.familyName!,
              'due ${l10n.formatMediumDate(t.dueAt)}',
              if (t.overdue) 'overdue',
            ].join(' · '),
            style: TextStyle(
              color: t.overdue ? TjTone.danger.foreground : null,
            ),
          ),
          onTap: () => _details(t),
          trailing: _can('task.manage') ? _moveMenu(t) : null,
        );
      },
    );
  }

  Widget _moveMenu(TaskItem t) {
    final moves = taskTransitions[t.status]!;
    if (moves.isEmpty) return const SizedBox.shrink();
    return PopupMenuButton<String>(
      tooltip: 'Change status',
      onSelected: (s) => _move(t, s),
      itemBuilder: (_) => [
        for (final s in moves)
          PopupMenuItem(
            value: s,
            child: Text(
              s == 'OPEN'
                  ? 'Reopen'
                  : 'Mark ${taskStatusLabels[s]!.toLowerCase()}',
            ),
          ),
      ],
    );
  }

  Widget _boardView(List<TaskItem> tasks) => Row(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      for (final status in const [
        'OPEN',
        'IN_PROGRESS',
        'WAITING',
        'COMPLETED',
      ])
        Expanded(
          child: Padding(
            padding: const EdgeInsets.only(right: TjSpace.sm),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  taskStatusLabels[status]!,
                  style: Theme.of(context).textTheme.titleSmall,
                ),
                const SizedBox(height: TjSpace.sm),
                for (final t in tasks.where((t) => t.status == status))
                  Card(
                    child: ListTile(
                      title: Text(t.title),
                      subtitle: t.familyName == null
                          ? null
                          : Text(t.familyName!),
                      onTap: () => _details(t),
                      trailing: _can('task.manage') ? _moveMenu(t) : null,
                    ),
                  ),
              ],
            ),
          ),
        ),
    ],
  );
}

class _NewTaskDialog extends ConsumerStatefulWidget {
  const _NewTaskDialog({this.familyId, this.familyName});
  final String? familyId;
  final String? familyName;

  @override
  ConsumerState<_NewTaskDialog> createState() => _NewTaskDialogState();
}

class _NewTaskDialogState extends ConsumerState<_NewTaskDialog> {
  final _title = TextEditingController();
  final _description = TextEditingController();
  DateTime _due = DateTime.now().add(const Duration(days: 1));
  String _priority = 'NORMAL';
  ApiError? _error;
  bool _busy = false;

  @override
  void dispose() {
    _title.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final auth = ref.read(authControllerProvider);
    if (auth is! SignedIn || _title.text.trim().isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final task = await ref
          .read(tasksApiProvider)
          .create(
            title: _title.text.trim(),
            description: _description.text.trim(),
            ownerId: auth.me.id,
            dueAt: _due,
            priority: _priority,
            familyId: widget.familyId,
          );
      if (mounted) Navigator.of(context).pop(task);
    } on ApiError catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(
      widget.familyName == null
          ? 'New task'
          : 'New task for ${widget.familyName}',
    ),
    content: SizedBox(
      width: 420,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (_error != null) ...[
            TjAlert(
              _error!.fieldErrors.firstOrNull?.message ?? errorMessage(_error!),
            ),
            const SizedBox(height: TjSpace.md),
          ],
          TjTextField(label: 'Title', controller: _title, maxLength: 200),
          TjTextField(
            label: 'Notes (optional)',
            controller: _description,
            maxLength: 4000,
          ),
          TjDateField(
            label: 'Due',
            value: _due,
            firstDate: DateTime.now(),
            onChanged: (d) => setState(() => _due = d),
          ),
          const SizedBox(height: TjSpace.md),
          TjSelect<String>(
            label: 'Priority',
            value: _priority,
            options: const ['LOW', 'NORMAL', 'HIGH', 'URGENT'],
            labelOf: (p) => p[0] + p.substring(1).toLowerCase(),
            onChanged: (v) => setState(() => _priority = v ?? _priority),
          ),
        ],
      ),
    ),
    actions: [
      TjButton(
        label: 'Cancel',
        variant: TjButtonVariant.text,
        onPressed: () => Navigator.of(context).pop(),
      ),
      TjButton(label: 'Create task', busy: _busy, onPressed: _save),
    ],
  );
}

class TasksScreen extends StatelessWidget {
  const TasksScreen({this.openTaskId, super.key});
  final String? openTaskId;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(TjSpace.pageGutterDesktop),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Tasks', style: Theme.of(context).textTheme.headlineSmall),
        const SizedBox(height: TjSpace.md),
        Expanded(child: TasksView(openTaskId: openTaskId)),
      ],
    ),
  );
}
