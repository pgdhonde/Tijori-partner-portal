import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:tijori_partner/core/files/picked_file.dart';
import 'package:web/web.dart' as web;

Future<PickedFile?> pickFile({List<String> accept = const []}) {
  final completer = Completer<PickedFile?>();
  final input = web.HTMLInputElement()
    ..type = 'file'
    ..accept = accept.join(',');
  input
    ..onchange = ((web.Event _) {
      final file = input.files?.item(0);
      if (file == null) {
        completer.complete(null);
        return;
      }
      final reader = web.FileReader();
      reader
        ..onload = ((web.Event _) {
          final buffer = (reader.result as JSArrayBuffer?)?.toDart;
          completer.complete(
            buffer == null
                ? null
                : PickedFile(
                    name: file.name,
                    contentType: file.type,
                    bytes: Uint8List.view(buffer),
                  ),
          );
        }).toJS
        ..onerror = ((web.Event _) => completer.complete(null)).toJS
        ..readAsArrayBuffer(file);
    }).toJS
    ..click();
  return completer.future;
}
