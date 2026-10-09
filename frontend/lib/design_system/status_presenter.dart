import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// The status families the API returns (design §15). Each maps API enum
/// codes to wording, tone and icon in exactly one place; no widget decides
/// status semantics itself.
enum StatusKind {
  organisation,
  user,
  familyLink,
  file,
  request,
  consent,
  grant,
  verification,
  deviceKey,
  checklistItem,
  permissionStatus,
  commission,
  referralStage,
}

@immutable
class StatusView {
  const StatusView(this.label, this.tone, this.icon);
  final String label;
  final TjTone tone;
  final IconData icon;
}

abstract final class StatusPresenter {
  static const IconData _pending = Icons.schedule;
  static const IconData _ok = Icons.check_circle_outline;
  static const IconData _stop = Icons.block;
  static const IconData _warn = Icons.warning_amber_outlined;
  static const IconData _done = Icons.task_alt;

  static const Map<StatusKind, Map<String, StatusView>> _views = {
    StatusKind.organisation: {
      'DRAFT': StatusView('Draft', TjTone.neutral, Icons.edit_note),
      'SUBMITTED': StatusView('Submitted', TjTone.info, _pending),
      'UNDER_REVIEW': StatusView('Under review', TjTone.info, _pending),
      'ADDITIONAL_INFO_REQUIRED': StatusView(
        'Information needed',
        TjTone.warning,
        _warn,
      ),
      'APPROVED': StatusView('Approved', TjTone.success, _ok),
      'ACTIVE': StatusView('Active', TjTone.success, _ok),
      'SUSPENDED': StatusView('Suspended', TjTone.danger, _stop),
      'REJECTED': StatusView('Rejected', TjTone.danger, _stop),
      'TERMINATED': StatusView('Terminated', TjTone.neutral, _stop),
    },
    StatusKind.user: {
      'INVITED': StatusView('Invited', TjTone.info, Icons.mail_outline),
      'ACTIVE': StatusView('Active', TjTone.success, _ok),
      'LOCKED': StatusView('Locked', TjTone.warning, Icons.lock_outline),
      'DISABLED': StatusView('Disabled', TjTone.neutral, _stop),
      'OFFBOARDED': StatusView('Former member', TjTone.neutral, _stop),
    },
    StatusKind.familyLink: {
      'PENDING_CUSTOMER_ACCEPTANCE': StatusView(
        'Awaiting family',
        TjTone.info,
        _pending,
      ),
      'ACTIVE': StatusView('Linked', TjTone.success, _ok),
      'PAUSED': StatusView(
        'Paused by family',
        TjTone.warning,
        Icons.pause_circle_outline,
      ),
      'ENDED': StatusView('Ended', TjTone.neutral, _stop),
    },
    StatusKind.file: {
      'AWAITING_UPLOAD': StatusView('Uploading', TjTone.info, _pending),
      'PENDING_SCAN': StatusView('Checking file', TjTone.info, _pending),
      'CLEAN': StatusView('Ready', TjTone.success, _ok),
      'INFECTED': StatusView('Blocked: unsafe file', TjTone.danger, _stop),
      'REJECTED': StatusView('Rejected', TjTone.danger, _stop),
    },
    StatusKind.request: {
      'DRAFT': StatusView('Draft', TjTone.neutral, Icons.edit_note),
      'SENT': StatusView('Sent', TjTone.info, Icons.send_outlined),
      'VIEWED': StatusView('Viewed', TjTone.info, Icons.visibility_outlined),
      'PARTIALLY_COMPLETED': StatusView(
        'Partly answered',
        TjTone.warning,
        _pending,
      ),
      'SUBMITTED': StatusView('Answered', TjTone.info, Icons.inbox_outlined),
      'REVIEWED': StatusView('Reviewed', TjTone.info, _ok),
      'ACCEPTED': StatusView('Accepted', TjTone.success, _ok),
      'NEEDS_CLARIFICATION': StatusView(
        'Needs clarification',
        TjTone.warning,
        _warn,
      ),
      'CLOSED': StatusView('Closed', TjTone.neutral, _done),
      'CANCELLED': StatusView('Cancelled', TjTone.neutral, _stop),
    },
    StatusKind.consent: {
      'DRAFT': StatusView('Draft', TjTone.neutral, Icons.edit_note),
      'PENDING': StatusView('Awaiting approval', TjTone.info, _pending),
      'APPROVED': StatusView('Approved', TjTone.success, _ok),
      'PARTIALLY_APPROVED': StatusView('Partly approved', TjTone.warning, _ok),
      'DENIED': StatusView('Declined', TjTone.danger, _stop),
      'EXPIRED': StatusView(
        'Expired',
        TjTone.neutral,
        Icons.timer_off_outlined,
      ),
      'CANCELLED': StatusView('Cancelled', TjTone.neutral, _stop),
    },
    StatusKind.grant: {
      'SCHEDULED': StatusView('Starts later', TjTone.info, _pending),
      'ACTIVE': StatusView('Active', TjTone.success, _ok),
      'EXPIRED': StatusView(
        'Expired',
        TjTone.neutral,
        Icons.timer_off_outlined,
      ),
      'REVOKED': StatusView('Revoked', TjTone.danger, _stop),
    },
    StatusKind.verification: {
      'PENDING': StatusView('Checking', TjTone.info, _pending),
      'IN_REVIEW': StatusView('With a Tijori reviewer', TjTone.info, _pending),
      'VERIFIED': StatusView('Verified', TjTone.success, _ok),
      'REJECTED': StatusView('Not verified', TjTone.danger, _stop),
      'EXPIRED': StatusView(
        'Expired',
        TjTone.warning,
        Icons.timer_off_outlined,
      ),
    },
    StatusKind.deviceKey: {
      'NONE': StatusView('No device key', TjTone.neutral, Icons.key_off),
      'PENDING_ATTESTATION': StatusView(
        'Awaiting approval',
        TjTone.warning,
        _pending,
      ),
      'ACTIVE': StatusView('Active', TjTone.success, Icons.key),
      'REVOKED': StatusView('Revoked', TjTone.neutral, _stop),
    },
    StatusKind.checklistItem: {
      'PENDING': StatusView(
        'To do',
        TjTone.neutral,
        Icons.radio_button_unchecked,
      ),
      'DONE': StatusView('Done', TjTone.success, _ok),
      'REVIEWED': StatusView('Reviewed', TjTone.success, _done),
    },
    StatusKind.permissionStatus: {
      'NONE': StatusView(
        'No access granted',
        TjTone.neutral,
        Icons.lock_outline,
      ),
      'PENDING': StatusView('Access requested', TjTone.info, _pending),
      'ACTIVE': StatusView('Access granted', TjTone.success, _ok),
      'ACTIVE_EXPIRING': StatusView('Access expiring', TjTone.warning, _warn),
    },
    // Ledger entries (design §15.10).
    StatusKind.commission: {
      'PENDING': StatusView('Pending', TjTone.info, _pending),
      'APPROVED': StatusView('Approved', TjTone.success, _ok),
      'ON_HOLD': StatusView(
        'On hold',
        TjTone.warning,
        Icons.pause_circle_outline,
      ),
      'REVERSED': StatusView('Reversed', TjTone.neutral, Icons.undo),
      'PAID': StatusView('Paid', TjTone.success, _done),
    },
    StatusKind.referralStage: {
      'SIGNUP': StatusView('Signed up', TjTone.info, Icons.person_add_alt),
      'ACTIVATION': StatusView('Activated', TjTone.info, _ok),
      'SUBSCRIPTION': StatusView('Subscribed', TjTone.success, _ok),
      'PAYMENT': StatusView('Paid', TjTone.success, _done),
      'RENEWAL': StatusView('Renewed', TjTone.success, _done),
    },
  };

  /// Unknown codes (e.g. a newer server) render neutrally with the raw code,
  /// rather than crashing or guessing.
  static StatusView of(StatusKind kind, String code) =>
      _views[kind]?[code] ??
      StatusView(code, TjTone.neutral, Icons.help_outline);

  static Iterable<String> codes(StatusKind kind) =>
      _views[kind]?.keys ?? const [];
}
