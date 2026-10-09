import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

DateTime? _date(Object? value) =>
    value == null ? null : DateTime.parse(value as String).toLocal();

const taskStatusLabels = {
  'OPEN': 'Open',
  'IN_PROGRESS': 'In progress',
  'WAITING': 'Waiting',
  'COMPLETED': 'Completed',
  'CANCELLED': 'Cancelled',
};

/// Moves the board offers from each status (design §15.7).
const taskTransitions = {
  'OPEN': ['IN_PROGRESS', 'COMPLETED', 'CANCELLED'],
  'IN_PROGRESS': ['WAITING', 'COMPLETED', 'CANCELLED'],
  'WAITING': ['IN_PROGRESS', 'CANCELLED'],
  'COMPLETED': ['OPEN'],
  'CANCELLED': <String>[],
};

class TaskItem {
  const TaskItem({
    required this.id,
    required this.title,
    required this.description,
    required this.ownerId,
    required this.ownerName,
    required this.familyId,
    required this.familyName,
    required this.dueAt,
    required this.priority,
    required this.status,
    required this.overdue,
    required this.version,
  });

  factory TaskItem.fromJson(Map<String, dynamic> json) {
    final owner = json['owner'] as Map<String, dynamic>;
    final family = json['family'] as Map<String, dynamic>?;
    return TaskItem(
      id: json['id'] as String,
      title: json['title'] as String,
      description: json['description'] as String?,
      ownerId: owner['id'] as String,
      ownerName: owner['name'] as String?,
      familyId: family?['id'] as String?,
      familyName: family?['display_name'] as String?,
      dueAt: _date(json['due_at'])!,
      priority: json['priority'] as String,
      status: json['status'] as String,
      overdue: json['overdue'] as bool,
      version: json['version'] as int,
    );
  }

  final String id;
  final String title;
  final String? description;
  final String ownerId;
  final String? ownerName;
  final String? familyId;
  final String? familyName;
  final DateTime dueAt;
  final String priority;
  final String status;
  final bool overdue;
  final int version;

  TaskItem withStatus(String next) => TaskItem(
    id: id,
    title: title,
    description: description,
    ownerId: ownerId,
    ownerName: ownerName,
    familyId: familyId,
    familyName: familyName,
    dueAt: dueAt,
    priority: priority,
    status: next,
    overdue: overdue && next != 'COMPLETED' && next != 'CANCELLED',
    version: version,
  );
}

class TasksApi {
  TasksApi(this._client);
  final ApiClient _client;

  Future<List<TaskItem>> list({
    bool mine = false,
    String? status,
    String? familyId,
  }) async {
    final query = {
      if (mine) 'mine': 'true',
      'status': ?status,
      'family_id': ?familyId,
    };
    final qs = query.isEmpty ? '' : '?${Uri(queryParameters: query).query}';
    return [
      for (final t in (await _client.get('/tasks$qs'))['data'] as List<dynamic>)
        TaskItem.fromJson(t as Map<String, dynamic>),
    ];
  }

  Future<TaskItem> get(String id) async =>
      TaskItem.fromJson(await _client.get('/tasks/$id'));

  Future<TaskItem> create({
    required String title,
    required String ownerId,
    required DateTime dueAt,
    String priority = 'NORMAL',
    String? description,
    String? familyId,
  }) async {
    final result = await _client.request(
      'POST',
      '/tasks',
      body: {
        'title': title,
        if (description != null && description.isNotEmpty)
          'description': description,
        'owner': {'type': 'PARTNER_USER', 'id': ownerId},
        'family_id': ?familyId,
        'due_at': dueAt.toUtc().toIso8601String(),
        'priority': priority,
      },
    );
    return TaskItem.fromJson(result.json);
  }

  /// If-Match on the task's version; a 409 means someone changed it first.
  Future<TaskItem> update(TaskItem task, Map<String, dynamic> changes) async {
    final result = await _client.request(
      'PATCH',
      '/tasks/${task.id}',
      headers: {'If-Match': '"${task.version}"'},
      body: changes,
    );
    return TaskItem.fromJson(result.json);
  }
}

final tasksApiProvider = Provider<TasksApi>(
  (ref) => TasksApi(ref.watch(apiClientProvider)),
);
