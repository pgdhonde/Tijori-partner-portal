import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';
import 'package:tijori_partner/core/events/sse_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/events/sse_web.dart'
    as platform;

/// One server-sent event from `/partner/events/stream` (design §14.4).
class LiveEvent {
  const LiveEvent(this.type, this.data);
  final String type; // notification | access.revoked | session.revoked
  final Map<String, dynamic> data;

  List<String> ids(String key) => [
    for (final v in data[key] as List<dynamic>? ?? const []) '$v',
  ];
}

/// Opens a stream of raw SSE frames; the platform supplies fetch-streaming.
typedef StreamOpener =
    Stream<String> Function(Uri uri, Map<String, String> headers);

/// Splits an SSE byte stream into events (`event:` + `data:` lines).
Stream<LiveEvent> parseSse(Stream<String> chunks) async* {
  var buffer = '';
  await for (final chunk in chunks) {
    // ignore: use_string_buffers - complete events are sliced off the front
    buffer += chunk.replaceAll('\r\n', '\n');
    while (true) {
      final end = buffer.indexOf('\n\n');
      if (end < 0) break;
      final block = buffer.substring(0, end);
      buffer = buffer.substring(end + 2);
      String? type;
      final data = StringBuffer();
      for (final line in block.split('\n')) {
        if (line.startsWith('event:')) type = line.substring(6).trim();
        if (line.startsWith('data:')) data.write(line.substring(5).trim());
      }
      if (type == null || data.isEmpty) continue; // heartbeats, retry hints
      yield LiveEvent(type, LiveEvents.decode(data.toString()));
    }
  }
}

/// Keeps one stream open while signed in, reconnecting with backoff. When
/// streaming is unavailable, listeners fall back to polling (they also poll
/// on [polling]); security never depends on this channel, because the server
/// re-checks access on every request.
class LiveEvents {
  LiveEvents(this._client, {StreamOpener? opener})
    : _open = opener ?? platform.openEventStream;

  final ApiClient _client;
  final StreamOpener _open;
  final _events = StreamController<LiveEvent>.broadcast();
  StreamSubscription<LiveEvent>? _sub;
  Timer? _retry;
  int _failures = 0;
  bool _running = false;

  /// True while the stream is down; screens poll instead.
  final ValueNotifier<bool> polling = ValueNotifier(true);

  Stream<LiveEvent> get events => _events.stream;

  static Map<String, dynamic> decode(String json) {
    try {
      final Object? value = jsonDecode(json);
      return value is Map<String, dynamic> ? value : const {};
    } on FormatException {
      return const {};
    }
  }

  void start() {
    if (_running) return;
    _running = true;
    _connect();
  }

  void stop() {
    _running = false;
    _retry?.cancel();
    unawaited(_sub?.cancel());
    _sub = null;
    polling.value = true;
  }

  void _connect() {
    if (!_running || !_client.hasAccessToken) return;
    _sub =
        parseSse(
          _open(_client.streamUri('/events/stream'), _client.streamHeaders()),
        ).listen(
          (event) {
            _failures = 0;
            polling.value = false;
            _events.add(event);
          },
          onError: (_) => _reconnect(),
          onDone: _reconnect,
          cancelOnError: true,
        );
  }

  void _reconnect() {
    polling.value = true;
    _sub = null;
    if (!_running) return;
    _failures = (_failures + 1).clamp(0, 6);
    _retry = Timer(Duration(seconds: 1 << _failures), _connect);
  }

  void dispose() {
    stop();
    unawaited(_events.close());
    polling.dispose();
  }
}

final liveEventsProvider = Provider<LiveEvents>((ref) {
  final live = LiveEvents(ref.watch(apiClientProvider));
  ref.onDispose(live.dispose);
  return live;
});
