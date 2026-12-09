/*
 * Based on libserialport (https://sigrok.org/wiki/Libserialport).
 *
 * Copyright (C) 2010-2012 Bert Vermeulen <bert@biot.com>
 * Copyright (C) 2010-2015 Uwe Hermann <uwe@hermann-uwe.de>
 * Copyright (C) 2013-2015 Martin Ling <martin-libserialport@earth.li>
 * Copyright (C) 2013 Matthias Heidbrink <m-sigrok@heidbrink.biz>
 * Copyright (C) 2014 Aurelien Jacobs <aurel@gnuage.org>
 * Copyright (C) 2020 J-P Nurmi <jpnurmi@gmail.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Lesser General Public License as
 * published by the Free Software Foundation, either version 3 of the
 * License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

import 'dart:ffi' as ffi;
import 'dart:io' show Directory, File, Platform;

import 'package:dylib/dylib.dart';
import 'package:libserialport/src/bindings.dart';

/// The developer override, as a `--dart-define=LIBSERIALPORT_PATH=...`
/// compile-time define or as the environment variable of the same name.
const String _overrideName = 'LIBSERIALPORT_PATH';

/// Whether the override was passed as a compile-time define, and its value.
///
/// These are read in a constant context on purpose: a non-constant
/// `String.fromEnvironment` call (the one `package:dylib` makes) is folded by
/// neither AOT compilers nor `flutter test`, so the define would be invisible
/// there. `bool.hasEnvironment` keeps an empty define distinguishable from a
/// missing one.
const bool _overrideDefined = bool.hasEnvironment(_overrideName);
const String _overrideValue = String.fromEnvironment(_overrideName);

/// The frameworks that `flutter_libserialport` bundles into a macOS
/// application, relative to `Contents/Frameworks` (the `../Frameworks/...`
/// paths seen from `Contents/MacOS`), in precedence order: SwiftPM first, then
/// CocoaPods.
const List<String> _bundledFrameworks = <String>[
  'flutter-libserialport.framework/flutter-libserialport',
  'libserialport.framework/libserialport',
];

LibSerialPort? _dylib;
LibSerialPort get dylib {
  return _dylib ??= LibSerialPort(
    ffi.DynamicLibrary.open(_resolveDylibPath()),
  );
}

String _resolveDylibPath() {
  // Windows, Linux and Android keep the original lookup untouched.
  return Platform.isMacOS ? _macOSDylibPath() : _standaloneDylibPath();
}

/// The developer override, then the framework bundled next to
/// [Platform.resolvedExecutable] (SwiftPM before CocoaPods, chosen by presence
/// only), then the standalone library.
///
/// Bundled frameworks are only looked up for an executable in the
/// `<name>.app/Contents/MacOS/<executable>` layout of a packaged application: a
/// standalone executable never picks up a `Frameworks` directory that happens
/// to sit next to it.
///
/// The selected library is opened as it is: when it cannot be loaded the error
/// is reported instead of being masked by another bundled framework or by the
/// standalone library.
String _macOSDylibPath() {
  final override = _macOSOverride();
  if (override.isNotEmpty) {
    return override;
  }

  // Absolute, so it does not depend on the current directory and keeps working
  // when the application is relocated or its path contains spaces.
  final contents = _applicationContents();
  if (contents != null) {
    for (final relative in _bundledFrameworks) {
      final path = '${contents.path}/Frameworks/$relative';
      if (File(path).existsSync()) {
        return path;
      }
    }
  }

  // An empty define hides the environment variable, so the variable is not
  // consulted again here. An empty value resolves to the bare platform library
  // name, which is what `package:dylib` produces for it either way.
  return _overrideDefined
      ? resolveDylibName('serialport')
      : _standaloneDylibPath();
}

/// The `Contents` directory of the application bundle that
/// [Platform.resolvedExecutable] belongs to, or `null` when the executable does
/// not run from the `<name>.app/Contents/MacOS/<executable>` layout of a
/// packaged macOS application - a standalone executable, for example.
///
/// Only the names of these three ancestors are inspected: the application and
/// the executable may have different names, and no incidental bundle file is
/// required.
Directory? _applicationContents() {
  final macos = File(Platform.resolvedExecutable).parent;
  if (_basename(macos.path) != 'MacOS') {
    return null;
  }
  final contents = macos.parent;
  if (_basename(contents.path) != 'Contents') {
    return null;
  }
  final application = contents.parent;
  if (!_basename(application.path).endsWith('.app')) {
    return null;
  }
  return contents;
}

/// The last segment of [path].
String _basename(String path) {
  final separator = Platform.pathSeparator;
  final index = path.lastIndexOf(separator);
  return index == -1 ? path : path.substring(index + 1);
}

/// The lookup this package has always used.
String _standaloneDylibPath() {
  return resolveDylibPath(
    'serialport',
    dartDefine: _overrideName,
    environmentVariable: _overrideName,
  );
}

/// The developer override on macOS as a library path, or `''` when none is set.
///
/// A compile-time define wins over the environment variable, and an empty
/// define disables the override instead of unmasking the variable. A non-empty
/// value follows the `package:dylib` conventions: an existing file is used as
/// it is, an existing directory gets the platform library name appended, and
/// anything else is a library name.
String _macOSOverride() {
  final value = _overrideDefined
      ? _overrideValue
      : Platform.environment[_overrideName] ?? '';
  if (value.isEmpty) {
    return '';
  }

  if (File(value).existsSync()) {
    return value;
  }
  final library = resolveDylibName('serialport');
  if (Directory(value).existsSync()) {
    final separator = Platform.pathSeparator;
    final directory = value.endsWith(separator)
        ? value.substring(0, value.length - 1)
        : value;
    return '$directory$separator$library';
  }
  return resolveDylibName(value);
}
