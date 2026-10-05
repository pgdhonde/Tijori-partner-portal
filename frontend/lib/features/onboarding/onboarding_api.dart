import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:tijori_partner/core/api/api_client.dart';

/// Onboarding sections in wizard order (design §10.1).
const onboardingSections = <String>[
  'organisation',
  'contacts',
  'professional',
  'locations',
  'commercial',
];

const sectionTitles = <String, String>{
  'organisation': 'Organisation',
  'contacts': 'Contacts',
  'professional': 'Professional details',
  'locations': 'Locations',
  'commercial': 'About your practice',
};

/// Statuses in which the organisation is still onboarding: the app shows
/// the onboarding journey instead of the full portal (design §7.6).
const onboardingStatuses = {
  'DRAFT',
  'SUBMITTED',
  'UNDER_REVIEW',
  'ADDITIONAL_INFO_REQUIRED',
  'APPROVED',
};

class SectionStatus {
  const SectionStatus({
    required this.complete,
    required this.required,
    required this.missing,
  });

  factory SectionStatus.fromJson(Map<String, dynamic> json) => SectionStatus(
    complete: json['status'] == 'COMPLETE',
    required: json['required'] as bool,
    missing: [for (final m in json['missing'] as List<dynamic>) '$m'],
  );

  final bool complete;
  final bool required;
  final List<String> missing;
}

class EvidenceFile {
  const EvidenceFile({
    required this.id,
    required this.contentType,
    required this.sizeBytes,
    required this.status,
  });

  factory EvidenceFile.fromJson(Map<String, dynamic> json) => EvidenceFile(
    id: json['id'] as String,
    contentType: json['content_type'] as String,
    sizeBytes: json['size_bytes'] as int,
    status: json['status'] as String,
  );

  final String id;
  final String contentType;
  final int sizeBytes;
  final String status;
}

class VerificationInfo {
  const VerificationInfo({
    required this.id,
    required this.type,
    required this.status,
    required this.evidence,
  });

  factory VerificationInfo.fromJson(Map<String, dynamic> json) =>
      VerificationInfo(
        id: json['id'] as String,
        type: json['type'] as String,
        status: json['status'] as String,
        evidence: [
          for (final e in json['evidence'] as List<dynamic>? ?? const [])
            EvidenceFile.fromJson(e as Map<String, dynamic>),
        ],
      );

  final String id;
  final String type;
  final String status;
  final List<EvidenceFile> evidence;

  String get label => verificationLabels[type] ?? type;
}

const verificationLabels = <String, String>{
  'PAN': 'PAN',
  'GSTIN': 'GSTIN',
  'CIN_LLPIN': 'CIN / LLPIN',
  'PROFESSIONAL_REGISTRATION': 'Professional registration',
  'BANK_ACCOUNT': 'Bank account',
};

class AgreementSummary {
  const AgreementSummary({
    required this.templateId,
    required this.kind,
    required this.version,
    required this.title,
    required this.accepted,
  });

  factory AgreementSummary.fromJson(Map<String, dynamic> json) =>
      AgreementSummary(
        templateId: json['template_id'] as String,
        kind: json['kind'] as String,
        version: json['version'] as int,
        title: json['title'] as String,
        accepted: json['accepted'] as bool,
      );

  final String templateId;
  final String kind;
  final int version;
  final String title;
  final bool accepted;
}

class ReviewQuestion {
  const ReviewQuestion({required this.question, this.section});

  factory ReviewQuestion.fromJson(Map<String, dynamic> json) => ReviewQuestion(
    question: json['question'] as String,
    section: json['section'] as String?,
  );

  final String question;
  final String? section;
}

class OnboardingOverview {
  const OnboardingOverview({
    required this.status,
    required this.partnerType,
    required this.sections,
    required this.sectionStatus,
    required this.verifications,
    required this.agreements,
    required this.reviewQuestions,
    required this.canSubmit,
  });

  factory OnboardingOverview.fromJson(Map<String, dynamic> json) {
    final sections = json['sections'] as Map<String, dynamic>;
    final status = json['section_status'] as Map<String, dynamic>;
    return OnboardingOverview(
      status: json['status'] as String,
      partnerType: json['partner_type'] as String,
      sections: {
        for (final e in sections.entries)
          e.key: Map<String, dynamic>.from(e.value as Map),
      },
      sectionStatus: {
        for (final e in status.entries)
          e.key: SectionStatus.fromJson(e.value as Map<String, dynamic>),
      },
      verifications: [
        for (final v in json['verifications'] as List<dynamic>)
          VerificationInfo.fromJson(v as Map<String, dynamic>),
      ],
      agreements: [
        for (final a in json['agreements'] as List<dynamic>)
          AgreementSummary.fromJson(a as Map<String, dynamic>),
      ],
      reviewQuestions: [
        for (final q in json['review_questions'] as List<dynamic>? ?? const [])
          ReviewQuestion.fromJson(q as Map<String, dynamic>),
      ],
      canSubmit: json['can_submit'] as bool,
    );
  }

  final String status;
  final String partnerType;
  final Map<String, Map<String, dynamic>> sections;
  final Map<String, SectionStatus> sectionStatus;
  final List<VerificationInfo> verifications;
  final List<AgreementSummary> agreements;
  final List<ReviewQuestion> reviewQuestions;
  final bool canSubmit;

  bool get editable =>
      status == 'DRAFT' || status == 'ADDITIONAL_INFO_REQUIRED';
}

/// The full text of an agreement version, with the hash the server stores.
class AgreementDocument {
  const AgreementDocument({
    required this.templateId,
    required this.kind,
    required this.version,
    required this.title,
    required this.document,
    required this.sha256,
    required this.accepted,
    required this.requiresReacceptance,
  });

  factory AgreementDocument.fromJson(Map<String, dynamic> json) =>
      AgreementDocument(
        templateId: json['template_id'] as String,
        kind: json['kind'] as String,
        version: json['version'] as int,
        title: json['title'] as String,
        document: json['document'] as String,
        sha256: json['document_sha256'] as String,
        accepted: json['accepted'] as bool,
        requiresReacceptance: json['requires_reacceptance'] as bool,
      );

  final String templateId;
  final String kind;
  final int version;
  final String title;
  final String document;
  final String sha256;
  final bool accepted;
  final bool requiresReacceptance;
}

class EvidenceUpload {
  const EvidenceUpload({
    required this.fileId,
    required this.url,
    required this.fields,
  });

  factory EvidenceUpload.fromJson(Map<String, dynamic> json) => EvidenceUpload(
    fileId: json['file_id'] as String,
    url: json['upload_url'] as String,
    fields: {
      for (final e in (json['fields'] as Map<String, dynamic>).entries)
        e.key: '${e.value}',
    },
  );

  final String fileId;
  final String url;
  final Map<String, String> fields;
}

class OnboardingApi {
  OnboardingApi(this._api);
  final ApiClient _api;

  Future<OnboardingOverview> overview() async =>
      OnboardingOverview.fromJson(await _api.get('/onboarding'));

  /// Saves only the fields given (save-as-draft); server errors come back
  /// as field errors on the ApiError.
  Future<OnboardingOverview> saveSection(
    String section,
    Map<String, dynamic> fields,
  ) async => OnboardingOverview.fromJson(
    (await _api.request(
      'PATCH',
      '/onboarding/sections/$section',
      body: fields,
    )).json,
  );

  Future<OnboardingOverview> submit() async =>
      OnboardingOverview.fromJson(await _api.post('/onboarding/submit'));

  Future<EvidenceUpload> requestUpload({
    required String verificationType,
    required String contentType,
    required int sizeBytes,
  }) async => EvidenceUpload.fromJson(
    await _api.post(
      '/onboarding/evidence/uploads',
      body: {
        'verification_type': verificationType,
        'content_type': contentType,
        'size_bytes': sizeBytes,
      },
    ),
  );

  Future<void> completeUpload(String fileId) =>
      _api.post('/onboarding/evidence/$fileId/complete');

  Future<List<AgreementDocument>> agreements() async {
    final body = await _api.get('/agreements');
    return [
      for (final a in body['data'] as List<dynamic>)
        AgreementDocument.fromJson(a as Map<String, dynamic>),
    ];
  }

  Future<void> accept(AgreementDocument agreement) => _api.post(
    '/agreements/${agreement.templateId}/accept',
    body: {'document_sha256': agreement.sha256},
  );

  /// Public partner application (no session). Always answers the same way.
  Future<void> apply(Map<String, dynamic> application) =>
      _api.postPublic('/partner-applications', body: application);

  Future<void> acceptInvitation({
    required String token,
    required String password,
    String? fullName,
  }) => _api.post(
    '/auth/invitations/accept',
    body: {'token': token, 'password': password, 'full_name': ?fullName},
    auth: false,
  );

  Future<void> forgotPassword(String email) =>
      _api.post('/auth/password/forgot', body: {'email': email}, auth: false);

  Future<void> resetPassword({
    required String token,
    required String password,
  }) => _api.post(
    '/auth/password/reset',
    body: {'token': token, 'password': password},
    auth: false,
  );
}

final onboardingApiProvider = Provider<OnboardingApi>(
  (ref) => OnboardingApi(ref.watch(apiClientProvider)),
);
