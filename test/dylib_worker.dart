// Worker for test/dylib_test.dart.
//
// The resolution depends on per-process inputs: `Platform.resolvedExecutable`,
// the startup environment and the dynamic loader search path. This program is
// compiled with `dart compile exe` and copied into a disposable
// `<app>.app/Contents/MacOS` directory, so the tests exercise the real
// resolution and load path against a packaged application layout without any
// test-only hook in lib/.
import 'dart:io';

import 'package:libserialport/src/dylib.dart';

void main() {
  // An application that touched the environment before the library was loaded
  // must still find the bundled framework: Dart caches the environment map on
  // first use, so a later `setenv` is not visible here.
  final environment = Platform.environment;
  stdout.writeln('executable=${Platform.resolvedExecutable}');
  stdout.writeln('environment-variables=${environment.length}');
  try {
    stdout.writeln('loaded=${dylib.sp_get_major_package_version()}');
  } catch (error) {
    // One line, so the tests can assert on the resolved path inside the
    // dynamic loader's error message.
    stdout.writeln('error=$error'.replaceAll('\n', ' '));
  }
}
