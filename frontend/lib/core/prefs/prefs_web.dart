import 'package:web/web.dart' as web;

String? readPref(String key) {
  try {
    return web.window.localStorage.getItem(key);
  } on Object {
    return null;
  }
}

void writePref(String key, String value) {
  try {
    web.window.localStorage.setItem(key, value);
  } on Object {
    // Storage blocked or full: presets simply are not remembered.
  }
}
