import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/api/browser_stub.dart'
    if (dart.library.js_interop) 'package:tijori_partner/core/api/browser_web.dart'
    as browser;
import 'package:tijori_partner/core/crypto/device_key_store.dart';
import 'package:tijori_partner/core/crypto/jcs.dart';
import 'package:tijori_partner/core/events/live_events.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/tokens.dart';
import 'package:tijori_partner/features/auth/auth_controller.dart';
import 'package:tijori_partner/features/auth/auth_scaffold.dart';
import 'package:tijori_partner/features/devices/device_keys.dart';
import 'package:tijori_partner/features/sharing/sharing_api.dart';

/// Fetches presigned ciphertext (S3). Overridable in tests.
final ciphertextFetcherProvider = Provider<Future<List<int>> Function(String)>(
  (ref) => (url) async {
    final response = await http.get(Uri.parse(url));
    if (response.statusCode != 200) {
      throw StateError('The encrypted file could not be downloaded.');
    }
    return response.bodyBytes;
  },
);

/// Saves a permitted download. Overridable in tests.
final fileSaverProvider =
    Provider<void Function(String name, List<int> bytes, String type)>(
      (ref) => browser.saveBytes,
    );

/// Media types the viewer renders, by the magic bytes they must start with
/// (design §8.9). Anything else can only be downloaded, if allowed.
const _magic = <String, List<int>>{
  'application/pdf': [0x25, 0x50, 0x44, 0x46], // %PDF
  'image/png': [0x89, 0x50, 0x4E, 0x47],
  'image/jpeg': [0xFF, 0xD8, 0xFF],
};
const _textTypes = {'text/plain', 'text/csv', 'application/json'};

bool _looksLike(String mediaType, List<int> bytes) {
  final magic = _magic[mediaType];
  if (magic == null) return true;
  if (bytes.length < magic.length) return false;
  for (var i = 0; i < magic.length; i++) {
    if (bytes[i] != magic[i]) return false;
  }
  return true;
}

String _b64(List<int> bytes) => base64Url.encode(bytes).replaceAll('=', '');

/// Opens one share in this browser (T-102; REQ-ZK-005/006, design §8.6).
///
/// The server releases a wrapped key only for an active grant and this
/// device's key; the browser unwraps it and decrypts. Plaintext lives in
/// this widget only, and is dropped when it closes or the grant ends.
Future<void> showShareViewer(BuildContext context, String shareId) =>
    showDialog<void>(
      context: context,
      builder: (_) => ShareViewer(shareId: shareId),
    );

class ShareViewer extends ConsumerStatefulWidget {
  const ShareViewer({required this.shareId, super.key});
  final String shareId;

  @override
  ConsumerState<ShareViewer> createState() => _ShareViewerState();
}

class _ShareViewerState extends ConsumerState<ShareViewer> {
  ShareMeta? _meta;
  List<int>? _plaintext;
  String? _problem;
  Timer? _expiry;
  StreamSubscription<LiveEvent>? _revocations;

  @override
  void initState() {
    super.initState();
    // REQ-REV-003: drop the plaintext as soon as the family revokes access.
    _revocations = ref.read(liveEventsProvider).events.listen((e) {
      if (e.type == 'access.revoked' &&
          e.ids('share_ids').contains(widget.shareId) &&
          mounted) {
        setState(() {
          _plaintext = null;
          _problem = 'The family revoked this access.';
        });
      }
    });
    unawaited(_open());
  }

  @override
  void dispose() {
    _expiry?.cancel();
    unawaited(_revocations?.cancel());
    _plaintext = null;
    super.dispose();
  }

  void _fail(String message) {
    if (mounted) setState(() => _problem = message);
  }

  Future<void> _open() async {
    final auth = ref.read(authControllerProvider);
    if (auth is! SignedIn) return;
    final userId = auth.me.id;
    final sharing = ref.read(sharingApiProvider);
    final store = ref.read(deviceKeyStoreProvider);
    try {
      if (!store.available) {
        return _fail('Open shared documents in a browser with Web Crypto.');
      }
      final keys = await ref.read(deviceKeysProvider).list();
      final mine = keys.where((k) => k.currentDevice && k.status == 'ACTIVE');
      if (mine.isEmpty || await store.load(userId) == null) {
        return _fail(
          'Set up a device key for this browser in Settings to open '
          'shared documents.',
        );
      }
      final meta = await sharing.share(widget.shareId);
      if (mounted) setState(() => _meta = meta);
      final ciphertext =
          meta.inlineCiphertext ??
          _b64(await ref.read(ciphertextFetcherProvider)(meta.ciphertextUrl!));
      if (meta.sha256 != null &&
          await store.sha256Hex(ciphertext) != meta.sha256) {
        return _fail(
          'The encrypted file is damaged. Ask the family to share it again.',
        );
      }
      final wrapped = await sharing.shareKey(widget.shareId, mine.first.id);
      final m = meta.manifest;
      final aad = jcs({
        'crypto_version': m['crypto_version'],
        'share_id': m['share_id'],
        'family_id': m['family_id'],
        'object_kind': m['object_kind'],
        'object_ref': m['object_ref'],
        'schema_version': m['schema_version'],
      });
      final List<int> plaintext;
      try {
        plaintext = await store.decryptShare(
          userId,
          wrapped,
          ShareContent(
            nonce: meta.nonce!,
            aad: _b64(utf8.encode(aad)),
            ciphertext: ciphertext,
          ),
        );
      } on Object {
        unawaited(sharing.report(widget.shareId, 'DECRYPT_FAILED'));
        return _fail(
          'This document could not be decrypted on this device. '
          'Tijori has been told.',
        );
      }
      if (!_looksLike(meta.mediaType, plaintext)) {
        unawaited(sharing.report(widget.shareId, 'DECRYPT_FAILED'));
        return _fail('The file is not the type the family declared.');
      }
      unawaited(sharing.report(widget.shareId, 'VIEWED'));
      if (!mounted) return;
      setState(() => _plaintext = plaintext);
      final left = meta.expiresAt.difference(DateTime.now());
      _expiry = Timer(left.isNegative ? Duration.zero : left, () {
        if (mounted) {
          final until = MaterialLocalizations.of(
            context,
          ).formatMediumDate(meta.expiresAt);
          setState(() {
            _plaintext = null;
            _problem = 'Access ended. The family shared this until $until.';
          });
        }
      });
    } on ApiError catch (e) {
      _fail(switch (e.code) {
        'PERMISSION_REVOKED' => 'The family revoked this access.',
        'PERMISSION_EXPIRED' => 'Your access to this document has ended.',
        'PERMISSION_NOT_STARTED' =>
          'Your access to this document starts later.',
        'KEY_NOT_AUTHORISED' =>
          "Pending delivery to this device. The family's app delivers it "
              'the next time they open Tijori.',
        _ => errorMessage(e),
      });
    } on Object catch (e) {
      _fail(e is StateError ? e.message : 'This document could not be opened.');
    }
  }

  void _download() {
    final meta = _meta!;
    ref.read(fileSaverProvider)(
      'shared-${meta.shareId}',
      _plaintext!,
      meta.mediaType,
    );
    unawaited(ref.read(sharingApiProvider).report(meta.shareId, 'DOWNLOADED'));
  }

  @override
  Widget build(BuildContext context) {
    final meta = _meta;
    final plaintext = _plaintext;
    return AlertDialog(
      title: const Text('Shared document'),
      content: SizedBox(
        width: 720,
        height: 520,
        child: _problem != null
            ? Center(child: TjAlert(_problem!, tone: TjTone.warning))
            : plaintext == null || meta == null
            ? const Center(child: CircularProgressIndicator())
            : _Rendered(mediaType: meta.mediaType, bytes: plaintext),
      ),
      actions: [
        if (plaintext != null && meta != null && meta.downloadAllowed)
          TjButton(
            label: 'Download',
            icon: Icons.download,
            variant: TjButtonVariant.secondary,
            onPressed: _download,
          ),
        TjButton(
          label: 'Close',
          onPressed: () => Navigator.of(context).pop(),
        ),
      ],
    );
  }
}

/// Renders decrypted bytes without interpreting them as markup: text as
/// text, images through the image decoder, nothing executable (design §8.9).
class _Rendered extends StatelessWidget {
  const _Rendered({required this.mediaType, required this.bytes});
  final String mediaType;
  final List<int> bytes;

  @override
  Widget build(BuildContext context) {
    if (_textTypes.contains(mediaType)) {
      return SingleChildScrollView(
        child: Text(
          utf8.decode(bytes, allowMalformed: true),
          style: const TextStyle(fontFamily: 'monospace', fontSize: 14),
        ),
      );
    }
    if (mediaType.startsWith('image/') && mediaType != 'image/heic') {
      return InteractiveViewer(
        child: Image.memory(
          Uint8List.fromList(bytes),
          errorBuilder: (_, _, _) =>
              const TjAlert('This image could not be shown.'),
        ),
      );
    }
    return const Center(
      child: TjEmptyState(
        icon: Icons.description_outlined,
        title: 'Preview not available',
        message:
            'This file type cannot be previewed in the portal yet. '
            'Download it if the family allowed that.',
      ),
    );
  }
}
