import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

/// Server-sent events over `fetch` streaming (design §14.4). Unlike
/// `EventSource`, this sends the bearer token in a header, so it never
/// appears in a URL, a log or browser history. Cancelling the stream aborts
/// the request.
Stream<String> openEventStream(Uri uri, Map<String, String> headers) {
  final abort = web.AbortController();
  late final StreamController<String> out;
  out = StreamController<String>(
    onListen: () => unawaited(_pump(uri, headers, abort, out)),
    // ignore: unnecessary_lambdas - interop members cannot be torn off
    onCancel: () => abort.abort(),
  );
  return out.stream;
}

Future<void> _pump(
  Uri uri,
  Map<String, String> headers,
  web.AbortController abort,
  StreamController<String> out,
) async {
  try {
    final h = web.Headers();
    // ignore: unnecessary_lambdas - interop members cannot be torn off
    headers.forEach((k, v) => h.append(k, v));
    final response = await web.window
        .fetch(
          uri.toString().toJS,
          web.RequestInit(
            method: 'GET',
            headers: h,
            signal: abort.signal,
            cache: 'no-store',
            credentials: 'omit',
          ),
        )
        .toDart;
    final body = response.body;
    if (!response.ok || body == null) {
      throw StateError('event stream unavailable (${response.status})');
    }
    final reader = body.getReader() as web.ReadableStreamDefaultReader;
    final text = StringBuffer();
    final sink = utf8.decoder.startChunkedConversion(
      StringConversionSink.fromStringSink(text),
    );
    while (true) {
      final chunk = await reader.read().toDart;
      if (chunk.done) break;
      sink.add((chunk.value! as JSUint8Array).toDart);
      if (text.isNotEmpty) {
        out.add(text.toString());
        text.clear();
      }
    }
    sink.close();
  } on Object catch (e) {
    if (!out.isClosed) out.addError(e);
  } finally {
    if (!out.isClosed) await out.close();
  }
}
