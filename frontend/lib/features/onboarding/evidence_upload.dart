import 'package:http/http.dart' as http;
import 'package:tijori_partner/core/api/api_error.dart';
import 'package:tijori_partner/core/files/picked_file.dart';
import 'package:tijori_partner/features/onboarding/onboarding_api.dart';

const List<String> evidenceTypes = [
  'application/pdf',
  'image/png',
  'image/jpeg',
];
const int maxEvidenceBytes = 10 * 1024 * 1024;

/// Uploads proof for a verification (T-053, REQ-ONB-011).
///
/// The file goes straight to object storage with a presigned POST that pins
/// its key, exact size and type; the API never handles the bytes. It is
/// quarantined and virus-scanned before anyone can download it.
Future<void> uploadEvidence({
  required OnboardingApi api,
  required String verificationType,
  required PickedFile file,
  http.Client? storageClient,
}) async {
  if (!evidenceTypes.contains(file.contentType)) {
    throw const ApiError(
      status: 422,
      code: 'VALIDATION_FAILED',
      title: 'Upload a PDF, PNG or JPEG file.',
    );
  }
  if (file.bytes.length > maxEvidenceBytes) {
    throw const ApiError(
      status: 413,
      code: 'PAYLOAD_TOO_LARGE',
      title: 'The file is larger than 10 MB.',
    );
  }
  final upload = await api.requestUpload(
    verificationType: verificationType,
    contentType: file.contentType,
    sizeBytes: file.bytes.length,
  );
  final uri = Uri.parse(upload.url);
  if (uri.scheme != 'https' && uri.host != 'localhost') {
    // Dev stack without object storage hands out memory:// URLs.
    throw const ApiError(
      status: 503,
      code: 'STORAGE_UNAVAILABLE',
      title:
          'File storage is not available in this environment. '
          'Uploads work in staging and production.',
    );
  }
  // A plain client: no cookies or tokens go to the storage service.
  final client = storageClient ?? http.Client();
  try {
    final request = http.MultipartRequest('POST', uri)
      ..fields.addAll(upload.fields)
      ..files.add(
        http.MultipartFile.fromBytes('file', file.bytes, filename: file.name),
      );
    final response = await client.send(request);
    if (response.statusCode >= 300) {
      throw const ApiError(
        status: 502,
        code: 'UPLOAD_FAILED',
        title: 'The upload did not finish. Please try again.',
      );
    }
  } finally {
    if (storageClient == null) client.close();
  }
  await api.completeUpload(upload.fileId);
}
