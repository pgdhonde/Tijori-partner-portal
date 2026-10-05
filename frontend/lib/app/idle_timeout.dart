import 'dart:async';

import 'package:flutter/material.dart';

/// Signs the user out after a period without interaction (REQ-AUTH-012).
///
/// The server enforces the idle timeout regardless; this widget makes the
/// client match it, warns one minute before, and clears in-memory state.
class IdleTimeout extends StatefulWidget {
  const IdleTimeout({
    required this.timeout,
    required this.onTimeout,
    required this.child,
    this.warningBefore = const Duration(minutes: 1),
    super.key,
  });

  final Duration timeout;
  final Duration warningBefore;
  final VoidCallback onTimeout;
  final Widget child;

  @override
  State<IdleTimeout> createState() => _IdleTimeoutState();
}

class _IdleTimeoutState extends State<IdleTimeout> {
  Timer? _warn;
  Timer? _expire;
  bool _warning = false;

  @override
  void initState() {
    super.initState();
    _reset();
  }

  @override
  void didUpdateWidget(IdleTimeout oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.timeout != widget.timeout) _reset();
  }

  @override
  void dispose() {
    _warn?.cancel();
    _expire?.cancel();
    super.dispose();
  }

  void _reset() {
    _warn?.cancel();
    _expire?.cancel();
    if (_warning) setState(() => _warning = false);
    final warnAt = widget.timeout - widget.warningBefore;
    _warn = Timer(warnAt.isNegative ? Duration.zero : warnAt, () {
      if (mounted) setState(() => _warning = true);
    });
    _expire = Timer(widget.timeout, widget.onTimeout);
  }

  @override
  Widget build(BuildContext context) {
    return Listener(
      behavior: HitTestBehavior.translucent,
      onPointerDown: (_) => _reset(),
      onPointerSignal: (_) => _reset(),
      child: Focus(
        onKeyEvent: (_, _) {
          _reset();
          return KeyEventResult.ignored;
        },
        child: Stack(
          children: [
            widget.child,
            if (_warning)
              ModalBarrier(color: Colors.black.withValues(alpha: 0.4)),
            if (_warning)
              Center(
                child: AlertDialog(
                  title: const Text('Are you still there?'),
                  content: const Text(
                    'For your security you will be signed out in one minute '
                    'because of inactivity.',
                  ),
                  actions: [
                    FilledButton(
                      onPressed: _reset,
                      child: const Text('Stay signed in'),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}
