/// Indian rupee formatting (en-IN). The API sends integer paise; nothing here
/// uses floating point, so amounts are exact.
///
/// Digits are grouped the Indian way: the last three, then pairs
/// (₹12,34,567.89). Negative amounts use a true minus sign.
String formatInr(int minor, {bool paise = true}) {
  final negative = minor < 0;
  final abs = minor.abs();
  final rupees = abs ~/ 100;
  final digits = '$rupees';
  final buffer = StringBuffer();
  if (digits.length <= 3) {
    buffer.write(digits);
  } else {
    final head = digits.substring(0, digits.length - 3);
    final tail = digits.substring(digits.length - 3);
    for (var i = 0; i < head.length; i++) {
      if (i > 0 && (head.length - i).isEven) buffer.write(',');
      buffer.write(head[i]);
    }
    buffer
      ..write(',')
      ..write(tail);
  }
  final fraction = paise ? '.${'${abs % 100}'.padLeft(2, '0')}' : '';
  return '${negative ? '−' : ''}₹$buffer$fraction';
}

/// A rate such as 0.4321 as "43.2%".
String formatPercent(double rate) {
  final tenths = (rate * 1000).round();
  return '${tenths ~/ 10}.${tenths % 10}%';
}
