import 'dart:io';

import 'package:libserialport/libserialport.dart';
import 'package:test/test.dart';

/// Markers reported by the disposable fixture libraries, so every test proves
/// which library was opened and executed, not merely which path was preferred.
const int _swiftPmMarker = 1101;
const int _cocoaPodsMarker = 2202;
const int _standaloneMarker = 3303;
const int _overrideMarker = 4404;

void main() {
  test('load', () async {
    // Enumerating ports forces the native library to be loaded and used: a
    // missing or mismatched dylib/DLL fails this test instead of being
    // skipped. An empty list is valid on a machine without serial ports.
    final ports = await SerialPort.availablePorts;
    expect(ports, isA<List<String>>());
    for (final port in ports) {
      expect(port, isNotEmpty);
    }
  });

  group('macOS bundled frameworks', () {
    late Directory root;
    late Directory swiftPmFramework;
    late Directory cocoaPodsFramework;
    late String overrideLibrary;
    late String overrideDirectory;
    late String unloadable;
    late String searchDirectory;
    late String worker;
    late String defineWorker;
    late String emptyDefineWorker;

    setUpAll(() {
      root = _temporaryDirectory();
      swiftPmFramework =
          _framework(root, 'flutter-libserialport', _swiftPmMarker);
      cocoaPodsFramework = _framework(root, 'libserialport', _cocoaPodsMarker);
      overrideLibrary = _markerLibrary(root, 'override', _overrideMarker);
      // A path that exists, but is not a loadable dynamic library.
      unloadable = (File('${root.path}/not-a-library.dylib')
            ..writeAsStringSync('not a dynamic library\n'))
          .path;
      // The standalone library is looked up by name, so it is published through
      // the loader's search path instead of by an absolute path.
      searchDirectory = '${root.path}/standalone';
      final search = Directory(searchDirectory)..createSync();
      _markerLibrary(search, 'libserialport', _standaloneMarker);
      _markerLibrary(search, 'libserialport_override', _overrideMarker);
      overrideDirectory = '${root.path}/override directory';
      _markerLibrary(
        Directory(overrideDirectory)..createSync(),
        'libserialport',
        _overrideMarker,
      );
      worker = _compileWorker(root, 'worker');
      defineWorker =
          _compileWorker(root, 'worker-define', define: overrideLibrary);
      emptyDefineWorker =
          _compileWorker(root, 'worker-empty-define', define: '');
    });

    tearDownAll(() => root.deleteSync(recursive: true));

    test('loads the SwiftPM framework binary', () {
      final app = _App(root, 'Decaid SwiftPM')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework);

      expect(app.run('swiftpm').marker, _swiftPmMarker);
    });

    test('loads the CocoaPods framework binary', () {
      final app = _App(root, 'Decaid CocoaPods')
        ..install(worker)
        ..installCocoaPods(cocoaPodsFramework);

      expect(app.run('cocoapods').marker, _cocoaPodsMarker);
    });

    test('prefers SwiftPM when both framework layouts are present', () {
      final app = _App(root, 'Decaid Both')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework)
        ..installCocoaPods(cocoaPodsFramework);

      // Documented determinism: SwiftPM before CocoaPods.
      expect(app.run('both').marker, _swiftPmMarker);
    });

    test('loads the framework when the app and executable names differ', () {
      // An application bundle and its executable do not have to share a name.
      final app = _App(root, 'Decaid Renamed', executableName: 'serialport_ui')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework);

      expect(app.executable, endsWith('Contents/MacOS/serialport_ui'));
      expect(app.run('renamed').marker, _swiftPmMarker);
    });

    test('does not use an adjacent framework for a standalone executable', () {
      final layout = Directory('${root.path}/standalone application')
        ..createSync();
      Directory('${layout.path}/bin').createSync();
      final executable = '${layout.path}/bin/worker';
      File(worker).copySync(executable);
      // A plausible layout next to a standalone executable: the framework is
      // two directories above the executable, exactly where the application
      // bundle of a packaged executable keeps it.
      final adjacent = _framework(
        Directory('${layout.path}/Frameworks')..createSync(),
        'flutter-libserialport',
        _swiftPmMarker,
      );

      // Not a `<name>.app/Contents/MacOS/<executable>` executable, so the
      // bundled-framework lookup does not apply: the standalone library is used.
      expect(
        _run(executable, 'standalone', searchPath: searchDirectory).marker,
        _standaloneMarker,
      );

      // Control: the same executable and the same framework binary, but in the
      // layout of a packaged application, load the bundled framework.
      final app = _App(root, 'Decaid Standalone Control')
        ..install(worker)
        ..installSwiftPm(adjacent);

      expect(app.run('packaged').marker, _swiftPmMarker);
    });

    test('does not use a framework of a directory without the app suffix', () {
      // `<name>/Contents/MacOS/<executable>` without the application bundle
      // suffix is not the layout of a packaged application.
      final bundle = Directory('${root.path}/Decaid Unpackaged');
      final macos = Directory('${bundle.path}/Contents/MacOS')
        ..createSync(recursive: true);
      final executable = '${macos.path}/worker';
      File(worker).copySync(executable);
      _framework(
        Directory('${bundle.path}/Contents/Frameworks')..createSync(),
        'flutter-libserialport',
        _swiftPmMarker,
      );

      expect(
        _run(executable, 'unpackaged', searchPath: searchDirectory).marker,
        _standaloneMarker,
      );
    });

    test('resolves an absolute path that ignores the cwd and relocation', () {
      // The fixture is built outside the application and copied in, so the
      // application keeps only its own copy and can be relocated on its own.
      final source = _temporaryDirectory('libserialport framework source ');
      final framework =
          _framework(source, 'flutter-libserialport', _swiftPmMarker);
      final app = _App(root, 'Decaid Relocated')
        ..install(worker)
        ..installSwiftPm(framework);
      source.deleteSync(recursive: true);
      final frameworkCopy =
          Directory('${source.path}/flutter-libserialport.framework');
      expect(frameworkCopy.existsSync(), isFalse);

      expect(app.executable, startsWith('/'));
      expect(app.executable, contains(' '));
      expect(app.run('from-root', workingDirectory: root.path).marker,
          _swiftPmMarker);
      expect(app.run('from-elsewhere').marker, _swiftPmMarker);

      final relocated = _temporaryDirectory('libserialport relocated ');
      addTearDown(() => relocated.deleteSync(recursive: true));
      app.moveTo(relocated);

      // The versioned binary and its aliases are relative symlinks, so they
      // still resolve inside the relocated application.
      final current = Link('${app.swiftPmFramework}/Versions/Current');
      expect(Link(app.swiftPm).targetSync(),
          'Versions/Current/flutter-libserialport');
      expect(current.targetSync(), 'A');
      expect(File(app.swiftPm).resolveSymbolicLinksSync(),
          '${app.swiftPmFramework}/Versions/A/flutter-libserialport');

      final run = app.run('relocated');
      expect(run.executable, app.executable);
      expect(run.marker, _swiftPmMarker);
    });

    test('reports a load error of a present framework instead of falling back',
        () {
      final app = _App(root, 'Decaid Broken')
        ..install(worker)
        ..installBrokenSwiftPm()
        ..installCocoaPods(cocoaPodsFramework);

      // Both fallbacks would be masked by success: the CocoaPods framework and
      // the standalone library are valid and would report a marker.
      final run = app.run('load-error', searchPath: searchDirectory);
      expect(run.marker, isNull);
      expect(run.error, contains(app.swiftPm));
      expect(run.error, isNot(contains(app.cocoaPods)));
      expect(run.error, isNot(contains('libserialport.dylib')));
    });

    test(
        'reports a load error of an unloadable override instead of falling back',
        () {
      final app = _App(root, 'Decaid Broken Override')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework)
        ..installCocoaPods(cocoaPodsFramework);

      // The selected override is used as it is: the bundled frameworks and the
      // standalone library of the search path are valid and would report a
      // marker if the error were masked.
      final run = app.run('load-error-override',
          searchPath: searchDirectory, override: unloadable);
      expect(run.marker, isNull);
      expect(run.error, contains(unloadable));
      expect(run.error, isNot(contains(app.swiftPm)));
      expect(run.error, isNot(contains(app.cocoaPods)));
      expect(run.error, isNot(contains('libserialport.dylib')));
    });

    test('falls back to the standalone lookup when no framework is present',
        () {
      final app = _App(root, 'Decaid No Framework')..install(worker);
      Directory(app.frameworks).createSync(recursive: true);

      expect(
        app.run('standalone', searchPath: searchDirectory).marker,
        _standaloneMarker,
      );
    });

    test('lets the environment override win over a bundled framework', () {
      final app = _App(root, 'Decaid Override')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework)
        ..installCocoaPods(cocoaPodsFramework);

      expect(app.run('override', override: overrideLibrary).marker,
          _overrideMarker);
    });

    test('takes an override that is a directory, with or without a separator',
        () {
      final app = _App(root, 'Decaid Override Directory')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework);

      // `package:dylib` conventions: an existing directory gets the platform
      // library name appended, whether or not it ends with a separator.
      final withoutSeparator =
          app.run('directory', override: overrideDirectory);
      final withSeparator =
          app.run('directory-separator', override: '$overrideDirectory/');
      expect(withoutSeparator.marker, _overrideMarker);
      expect(withSeparator.marker, _overrideMarker);
    });

    test('takes an override that is a library name', () {
      final app = _App(root, 'Decaid Override Name')
        ..install(worker)
        ..installSwiftPm(swiftPmFramework);

      // Neither a file nor a directory, so `package:dylib` resolves the name to
      // `libserialport_override.dylib` on the loader's search path.
      final run = app.run('name',
          searchPath: searchDirectory, override: 'serialport_override');
      expect(run.marker, _overrideMarker);
    });

    test('lets a compile-time define win over the environment and the bundle',
        () {
      final app = _App(root, 'Decaid Define')
        ..install(defineWorker)
        ..installSwiftPm(swiftPmFramework);

      final environmentOverride = '${cocoaPodsFramework.path}/libserialport';
      expect(app.run('define', override: environmentOverride).marker,
          _overrideMarker);
    });

    test('lets an empty compile-time define mask the environment override', () {
      final app = _App(root, 'Decaid Empty Define')
        ..install(emptyDefineWorker)
        ..installSwiftPm(swiftPmFramework);

      // The empty define disables the override, like `package:dylib` resolves
      // an empty value, so the bundled framework is used instead.
      expect(app.run('empty-define', override: overrideLibrary).marker,
          _swiftPmMarker);
    });

    test('lets an empty compile-time define mask the override without a bundle',
        () {
      final app = _App(root, 'Decaid Empty Define Standalone')
        ..install(emptyDefineWorker);

      // No bundled framework either: the masked environment override must not be
      // used, so the platform default library of the search path is loaded.
      final run = app.run('empty-define-standalone',
          searchPath: searchDirectory, override: overrideLibrary);
      expect(run.marker, _standaloneMarker);
    });
  }, skip: Platform.isMacOS ? null : 'the bundled frameworks are macOS-only');
}

/// The Dart CLI used to compile the worker.
///
/// A missing CLI fails with an actionable message: the macOS resolver tests
/// must not be skipped silently.
String _dartCli() {
  try {
    if (Process.runSync('dart', <String>['--version']).exitCode == 0) {
      return 'dart';
    }
  } on ProcessException {
    // Reported below.
  }
  return fail('the Dart CLI is required to compile test/dylib_worker.dart; '
      'add the Dart SDK to PATH (for example flutter/bin/dart) and re-run');
}

/// Compiles test/dylib_worker.dart into a self-contained executable, so it can
/// run from a disposable application layout with its own
/// `Platform.resolvedExecutable`.
String _compileWorker(Directory directory, String name, {String? define}) {
  final output = '${directory.path}/$name';
  final result = Process.runSync(_dartCli(), <String>[
    'compile',
    'exe',
    if (define != null) '--define=LIBSERIALPORT_PATH=$define',
    '-o',
    output,
    'test/dylib_worker.dart',
  ]);
  if (result.exitCode != 0) {
    fail('dart compile exe failed: ${result.stdout}${result.stderr}');
  }
  return output;
}

/// Builds a disposable libserialport stand-in that reports [marker] from
/// `sp_get_major_package_version`. Nothing is checked in: the fixture is
/// compiled into the test's own temporary directory.
String _markerLibrary(Directory directory, String name, int marker) {
  return _markerBinary(directory, '$name.dylib', marker);
}

/// Builds a `<name>.framework` bundle in the versioned layout that macOS uses,
/// with relative symlinks, so a copy of it is self-contained and keeps working
/// when the application is copied or relocated.
///
///     <name>.framework/<name>             -> Versions/Current/<name>
///     <name>.framework/Versions/Current   -> A
///     <name>.framework/Versions/A/<name>  the fixture library
Directory _framework(Directory parent, String name, int marker) {
  final framework = Directory('${parent.path}/$name.framework');
  final version = Directory('${framework.path}/Versions/A')
    ..createSync(recursive: true);
  _markerBinary(version, name, marker);
  Link('${framework.path}/Versions/Current').createSync('A');
  Link('${framework.path}/$name').createSync('Versions/Current/$name');
  return framework;
}

/// Compiles the fixture library [fileName] into [directory] and returns its
/// path.
String _markerBinary(Directory directory, String fileName, int marker) {
  final source = File('${directory.path}/$fileName.c')
    ..writeAsStringSync(
      'int sp_get_major_package_version(void) { return $marker; }\n',
    );
  final library = '${directory.path}/$fileName';
  final result = Process.runSync(
    '/usr/bin/cc',
    <String>['-dynamiclib', '-o', library, source.path],
  );
  if (result.exitCode != 0) {
    fail('failed to build the fixture library $fileName: ${result.stderr}');
  }
  source.deleteSync();
  return library;
}

/// Copies [source] to [target], keeping symlinks as they are so that relative
/// links keep pointing inside the copy.
void _copyDirectory(Directory source, Directory target) {
  target.createSync(recursive: true);
  for (final entity in source.listSync(recursive: true, followLinks: false)) {
    final path = '${target.path}${entity.path.substring(source.path.length)}';
    if (entity is Link) {
      Link(path).createSync(entity.targetSync());
    } else if (entity is Directory) {
      Directory(path).createSync(recursive: true);
    } else if (entity is File) {
      entity.copySync(path);
    }
  }
}

/// A disposable directory whose path is the canonical one: on macOS
/// `/var/...` is a symlink to `/private/var/...` and `Platform
/// .resolvedExecutable` reports the canonical form, so the fixtures must use
/// it too.
Directory _temporaryDirectory([String prefix = 'libserialport dylib ']) {
  final directory = Directory.systemTemp.createTempSync(prefix);
  return Directory(directory.resolveSymbolicLinksSync());
}

/// What the worker reported: the executable it ran as, and either the marker it
/// loaded or the load error.
class _Run {
  _Run(this.executable, this.marker, this.error);

  factory _Run.parse(String output) {
    String? executable;
    int? marker;
    String? error;
    for (final line in output.split('\n')) {
      if (line.startsWith('executable=')) {
        executable = line.substring('executable='.length);
      } else if (line.startsWith('loaded=')) {
        marker = int.parse(line.substring('loaded='.length));
      } else if (line.startsWith('error=')) {
        error = line.substring('error='.length);
      }
    }
    if (executable == null) {
      fail('the worker reported no executable:\n$output');
    }
    return _Run(executable, marker, error);
  }

  final String executable;
  final int? marker;
  final String? error;
}

/// Runs the compiled worker [executable] and parses its report.
///
/// The child starts without the parent environment, so no ambient override can
/// influence the result. [searchPath] publishes fixtures through the dynamic
/// loader's search path, [override] sets the developer override.
_Run _run(
  String executable,
  String source, {
  String? workingDirectory,
  String? searchPath,
  String? override,
}) {
  final environment = <String, String>{};
  if (searchPath != null) {
    environment['DYLD_LIBRARY_PATH'] = searchPath;
  }
  if (override != null) {
    environment['LIBSERIALPORT_PATH'] = override;
  }
  final result = Process.runSync(
    executable,
    <String>[source],
    environment: environment,
    includeParentEnvironment: false,
    workingDirectory: workingDirectory ?? Directory.systemTemp.path,
  );
  if (result.exitCode != 0) {
    fail('$source: the worker exited with ${result.exitCode}:\n'
        '${result.stdout}${result.stderr}');
  }
  return _Run.parse('${result.stdout}');
}

/// A disposable `<name>.app` tree mirroring the layout that Flutter and macOS
/// produce around a packaged executable. [name] contains a space on purpose.
class _App {
  _App(Directory parent, String name, {String? executableName})
      : name = name,
        executableName = executableName ?? name,
        directory = Directory('${parent.path}/$name.app') {
    Directory('${directory.path}/Contents/MacOS').createSync(recursive: true);
  }

  final String name;
  final String executableName;
  Directory directory;

  /// `<app>.app/Contents/MacOS/<executable>`, i.e. what
  /// `Platform.resolvedExecutable` reports for a packaged desktop application.
  String get executable => '${directory.path}/Contents/MacOS/$executableName';

  String get frameworks => '${directory.path}/Contents/Frameworks';

  /// The SwiftPM framework bundle and its binary.
  String get swiftPmFramework => '$frameworks/flutter-libserialport.framework';

  String get swiftPm => '$swiftPmFramework/flutter-libserialport';

  /// The CocoaPods framework bundle and its binary.
  String get cocoaPodsFramework => '$frameworks/libserialport.framework';

  String get cocoaPods => '$cocoaPodsFramework/libserialport';

  void moveTo(Directory parent) {
    final target = '${parent.path}/$name.app';
    directory.renameSync(target);
    directory = Directory(target);
  }

  void install(String worker) => File(worker).copySync(executable);

  void installSwiftPm(Directory framework) =>
      _copyDirectory(framework, Directory(swiftPmFramework));

  void installCocoaPods(Directory framework) =>
      _copyDirectory(framework, Directory(cocoaPodsFramework));

  /// A present but unloadable framework binary, as a broken install leaves it.
  void installBrokenSwiftPm() => File(swiftPm).createSync(recursive: true);

  /// Runs the worker as this application and parses its report.
  _Run run(
    String source, {
    String? workingDirectory,
    String? searchPath,
    String? override,
  }) {
    return _run(
      executable,
      source,
      workingDirectory: workingDirectory,
      searchPath: searchPath,
      override: override,
    );
  }
}
