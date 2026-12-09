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
    late String swiftPmLibrary;
    late String cocoaPodsLibrary;
    late String overrideLibrary;
    late String standaloneDirectory;
    late String worker;
    late String defineWorker;
    late String emptyDefineWorker;

    setUpAll(() {
      root = _temporaryDirectory();
      swiftPmLibrary = _markerLibrary(root, 'swiftpm', _swiftPmMarker);
      cocoaPodsLibrary = _markerLibrary(root, 'cocoapods', _cocoaPodsMarker);
      overrideLibrary = _markerLibrary(root, 'override', _overrideMarker);
      // The standalone library is looked up by name, so it is published through
      // the loader's search path instead of by an absolute path.
      standaloneDirectory = '${root.path}/standalone';
      _markerLibrary(
        Directory(standaloneDirectory)..createSync(),
        'libserialport',
        _standaloneMarker,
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
        ..installSwiftPm(swiftPmLibrary);

      expect(app.run('swiftpm').marker, _swiftPmMarker);
    });

    test('loads the CocoaPods framework binary', () {
      final app = _App(root, 'Decaid CocoaPods')
        ..install(worker)
        ..installCocoaPods(cocoaPodsLibrary);

      expect(app.run('cocoapods').marker, _cocoaPodsMarker);
    });

    test('prefers SwiftPM when both framework layouts are present', () {
      final app = _App(root, 'Decaid Both')
        ..install(worker)
        ..installSwiftPm(swiftPmLibrary)
        ..installCocoaPods(cocoaPodsLibrary);

      // Documented determinism: SwiftPM before CocoaPods.
      expect(app.run('both').marker, _swiftPmMarker);
    });

    test('resolves an absolute path that ignores the cwd and relocation', () {
      final app = _App(root, 'Decaid Relocated')
        ..install(worker)
        ..installSwiftPm(swiftPmLibrary);

      expect(app.executable, startsWith('/'));
      expect(app.executable, contains(' '));
      expect(app.run('from-root', workingDirectory: root.path).marker,
          _swiftPmMarker);
      expect(app.run('from-elsewhere').marker, _swiftPmMarker);

      final relocated = _temporaryDirectory('libserialport relocated ');
      addTearDown(() => relocated.deleteSync(recursive: true));
      app.moveTo(relocated);
      final run = app.run('relocated');
      expect(run.executable, app.executable);
      expect(run.marker, _swiftPmMarker);
    });

    test('reports a load error of a present framework instead of falling back',
        () {
      final app = _App(root, 'Decaid Broken')
        ..install(worker)
        ..installBrokenSwiftPm()
        ..installCocoaPods(cocoaPodsLibrary);

      // Both fallbacks would be masked by success: the CocoaPods framework and
      // the standalone library are valid and would report a marker.
      final run =
          app.run('load-error', standaloneDirectory: standaloneDirectory);
      expect(run.marker, isNull);
      expect(run.error, contains(app.swiftPm));
      expect(run.error, isNot(contains(app.cocoaPods)));
      expect(run.error, isNot(contains('libserialport.dylib')));
    });

    test('falls back to the standalone lookup when no framework is present',
        () {
      final app = _App(root, 'Decaid No Framework')..install(worker);
      Directory(app.frameworks).createSync(recursive: true);

      expect(
        app.run('standalone', standaloneDirectory: standaloneDirectory).marker,
        _standaloneMarker,
      );
    });

    test('lets the environment override win over a bundled framework', () {
      final app = _App(root, 'Decaid Override')
        ..install(worker)
        ..installSwiftPm(swiftPmLibrary)
        ..installCocoaPods(cocoaPodsLibrary);

      expect(app.run('override', override: overrideLibrary).marker,
          _overrideMarker);
    });

    test('lets a compile-time define win over the environment and the bundle',
        () {
      final app = _App(root, 'Decaid Define')
        ..install(defineWorker)
        ..installSwiftPm(swiftPmLibrary);

      expect(app.run('define', override: cocoaPodsLibrary).marker,
          _overrideMarker);
    });

    test('lets an empty compile-time define mask the environment override', () {
      final app = _App(root, 'Decaid Empty Define')
        ..install(emptyDefineWorker)
        ..installSwiftPm(swiftPmLibrary);

      // The empty define disables the override, like `package:dylib` resolves
      // an empty value, so the bundled framework is used instead.
      expect(app.run('empty-define', override: overrideLibrary).marker,
          _swiftPmMarker);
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
  final source = File('${directory.path}/$name.c')
    ..writeAsStringSync(
      'int sp_get_major_package_version(void) { return $marker; }\n',
    );
  final library = '${directory.path}/$name.dylib';
  final result = Process.runSync(
    '/usr/bin/cc',
    <String>['-dynamiclib', '-o', library, source.path],
  );
  if (result.exitCode != 0) {
    fail('failed to build the fixture library $name: ${result.stderr}');
  }
  return library;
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

/// A disposable `<name>.app` tree mirroring the layout that Flutter and macOS
/// produce around a packaged executable. [name] contains a space on purpose.
class _App {
  _App(Directory parent, this.name)
      : directory = Directory('${parent.path}/$name.app') {
    Directory('${directory.path}/Contents/MacOS').createSync(recursive: true);
  }

  final String name;
  Directory directory;

  /// `<app>.app/Contents/MacOS/<name>`, i.e. what `Platform.resolvedExecutable`
  /// reports for a packaged desktop application.
  String get executable => '${directory.path}/Contents/MacOS/$name';

  String get frameworks => '${directory.path}/Contents/Frameworks';

  /// The SwiftPM layout.
  String get swiftPm =>
      '$frameworks/flutter-libserialport.framework/flutter-libserialport';

  /// The CocoaPods layout.
  String get cocoaPods => '$frameworks/libserialport.framework/libserialport';

  void moveTo(Directory parent) {
    final target = '${parent.path}/$name.app';
    directory.renameSync(target);
    directory = Directory(target);
  }

  void install(String worker) => File(worker).copySync(executable);

  void installSwiftPm(String library) => _link(swiftPm, library);

  void installCocoaPods(String library) => _link(cocoaPods, library);

  /// A present but unloadable framework binary, as a broken install leaves it.
  void installBrokenSwiftPm() => File(swiftPm).createSync(recursive: true);

  /// Runs the worker as this application and parses its report.
  ///
  /// The child starts without the parent environment, so no ambient override can
  /// influence the result. [standaloneDirectory] publishes the standalone
  /// fixture through the loader's search path, [override] sets the developer
  /// override.
  _Run run(
    String source, {
    String? workingDirectory,
    String? standaloneDirectory,
    String? override,
  }) {
    final environment = <String, String>{};
    if (standaloneDirectory != null) {
      environment['DYLD_LIBRARY_PATH'] = standaloneDirectory;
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

  void _link(String path, String library) {
    Directory(File(path).parent.path).createSync(recursive: true);
    Link(path).createSync(library);
  }
}
