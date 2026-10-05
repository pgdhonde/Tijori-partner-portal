import 'dart:typed_data';

import 'package:tijori_partner/core/files/file_picker_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/files/file_picker_web.dart'
    as platform;

/// A file chosen by the user, read into memory (evidence is at most 10 MiB).
class PickedFile {
  const PickedFile({
    required this.name,
    required this.contentType,
    required this.bytes,
  });

  final String name;
  final String contentType;
  final Uint8List bytes;
}

/// Opens the browser's file chooser. Resolves to null if nothing is chosen
/// (or on platforms without a browser, e.g. widget tests).
Future<PickedFile?> pickFile({List<String> accept = const []}) =>
    platform.pickFile(accept: accept);
