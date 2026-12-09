# Dart FFI bindings to libserialport

[![pub](https://img.shields.io/pub/v/libserialport.svg)](https://pub.dev/packages/libserialport)
![CI](https://github.com/jpnurmi/libserialport.dart/workflows/CI/badge.svg)
[![license: LGPL3+](https://img.shields.io/badge/license-LGPL3+-magenta.svg)](https://opensource.org/licenses/LGPL-3.0)

| **TIP:** See also [`flutter_libserialport`](https://pub.dev/packages/flutter_libserialport) for automatic building and deploying of libserialport. |
| --- |

This Dart package is based on [`libserialport`](https://sigrok.org/wiki/Libserialport),
which is a minimal C-library created by the [sigrok](https://sigrok.org/) project, and
released under the LGPL3+ license. 

Supported platforms:
- Linux
- macOS
- Windows
- Android

This package uses [dart:ffi](https://dart.dev/guides/libraries/c-interop) to call
`libserialport`'s C APIs, which implies that `libserialport` must be bundled to or deployed
with the host application. It can be tedious to build and deploy `libserialport` on all target
platforms, but in case you are building a Flutter app instead of a pure Dart app, there is
a ready-made drop-in solution called [`flutter_libserialport`](https://pub.dev/packages/flutter_libserialport)
that utilizes Flutter's build system to build and deploy `libserialport` on all supported platforms:

## Finding the library

`libserialport` is opened with `dart:ffi` in this order of precedence:

1. `LIBSERIALPORT_PATH`, as a `--dart-define` compile-time value, or - when no
   define was passed - as a startup environment variable. The value follows
   `package:dylib`'s conventions: an existing file is used as it is, an existing
   directory gets the platform library file name appended, and anything else is
   treated as a library name. On macOS an empty value (an empty define included)
   disables the override, and the define is read in a constant context so it is
   visible to release (AOT) builds and to `flutter test`; the other platforms
   resolve it with `package:dylib` exactly as before.
2. On macOS, a framework that [`flutter_libserialport`](https://pub.dev/packages/flutter_libserialport)
   bundled into the running application, derived from the directory of
   `Platform.resolvedExecutable`: `../Frameworks/flutter-libserialport.framework/flutter-libserialport`
   (Swift Package Manager) first, then `../Frameworks/libserialport.framework/libserialport`
   (CocoaPods). Only frameworks that are present are considered, and when both
   are present SwiftPM wins. The paths are absolute, so they do not depend on the
   current directory and keep working when the application is relocated or when
   its path contains spaces. These candidates are derived only when the
   executable runs from the `<name>.app/Contents/MacOS/<executable>` layout of a
   macOS application bundle - the names of the application and of its executable
   do not have to match, and no other bundle file is required. A standalone
   executable does not pick up a `Frameworks` directory that happens to sit next
   to it, and uses the platform default instead. The framework lookup does not
   depend on the environment, so it also works when `Platform.environment` was
   already read before the library was loaded.
3. Otherwise the platform default (`libserialport.dylib` on macOS,
   `libserialport.so` on Linux and Android, `serialport.dll` on Windows), resolved
   exactly as `package:dylib` has always resolved it.

A library that was selected and cannot be opened is reported as an error: there
is no silent fallback to another bundled framework or to the platform default.

## Usage

```dart
import 'package:libserialport/libserialport.dart';

final name = SerialPort.availablePorts.first;
final port = SerialPort(name);
if (!port.openReadWrite()) {
  print(SerialPort.lastError);
  exit(-1);
}

port.write(/* ... */);

final reader = SerialPortReader(port);
reader.stream.listen((data) {
  print('received: $data');
});
```

To use this package, add `libserialport` as a [dependency in your pubspec.yaml file](https://dart.dev/tools/pub/dependencies).
