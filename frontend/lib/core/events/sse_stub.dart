/// No browser (widget tests on the Dart VM): no stream; clients poll.
Stream<String> openEventStream(Uri uri, Map<String, String> headers) =>
    Stream<String>.error(UnsupportedError('Live events need a browser.'));
