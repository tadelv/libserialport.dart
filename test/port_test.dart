import 'dart:io';
import 'dart:typed_data';

import 'package:libserialport/libserialport.dart';
import 'package:test/test.dart';

const EBUSY = 16; // Device or resource busy

/// Milliseconds a blocking native read/write may wait before the round trip is
/// considered failed. Without a bound a stuck pty pair hangs the whole job.
const int ioTimeout = 1000;

int? get lastError => SerialPort.lastError?.errorCode;
String? get lastReason => SerialPort.lastError?.message;
Matcher get throwsError => throwsA(TypeMatcher<SerialPortError>());

String get unsupported => 'Unsupported platform. The tests require Linux.';
String missing(String dev) => 'Missing /dev/$dev. Please install tty0tty.';

/// Creates a serial port and releases it after the test, also when an
/// expectation fails halfway through the test body.
SerialPort createPort(String name) {
  final port = SerialPort(name);
  addTearDown(() async {
    if (port.isOpen) {
      await port.close();
    }
    port.dispose();
  });
  return port;
}

void main() {
  setUp(() {
    // https://github.com/lcgamboa/tty0tty
    expect(Platform.isLinux, isTrue, reason: unsupported);
    expect(File('/dev/tnt0').existsSync(), isTrue, reason: missing('tnt0'));
    expect(File('/dev/tnt1').existsSync(), isTrue, reason: missing('tnt1'));
  });

  test('open & close', () async {
    final tnt0 = createPort('/dev/tnt0');

    expect(await tnt0.openRead(), isTrue, reason: lastReason);
    expect(await tnt0.close(), isTrue, reason: lastReason);

    expect(await tnt0.openWrite(), isTrue, reason: lastReason);
    expect(await tnt0.close(), isTrue, reason: lastReason);

    expect(await tnt0.openReadWrite(), isTrue, reason: lastReason);
    expect(await tnt0.close(), isTrue, reason: lastReason);
  });

  test('read & write', () async {
    final tnt0 = createPort('/dev/tnt0');
    final tnt1 = createPort('/dev/tnt1');

    expect(await tnt0.openRead(), isTrue, reason: lastReason);
    expect(await tnt1.openWrite(), isTrue, reason: lastReason);

    final bytes = Uint8List.fromList([1, 2, 3]);
    expect(await tnt1.write(bytes, timeout: ioTimeout), bytes.length);
    expect(await tnt0.read(bytes.length, timeout: ioTimeout), equals(bytes));

    expect(await tnt0.close(), isTrue, reason: lastReason);
    expect(await tnt1.close(), isTrue, reason: lastReason);
  });

  test('throws', () async {
    final tnt0 = createPort('/dev/tnt0');
    final tnt1 = createPort('/dev/tnt1');

    expect(await tnt0.openRead(), isTrue, reason: lastReason);
    expect(await tnt1.openWrite(), isTrue, reason: lastReason);

    final bytes = Uint8List.fromList([1, 2, 3]);
    await expectLater(tnt0.write(bytes), throwsError);
    await expectLater(tnt1.read(bytes.length), throwsError);

    expect(await tnt0.close(), isTrue, reason: lastReason);
    expect(await tnt1.close(), isTrue, reason: lastReason);
  });

  test('busy', () async {
    // Two independently allocated instances: the one that owns the device and a
    // competing opener. Re-opening a single instance would overwrite its native
    // descriptor, so the handle that this test is meant to prove unreachable
    // would leak with no instance left to close it, and the check would exercise
    // the library's state machine instead of the device's exclusive open.
    final owner = createPort('/dev/tnt0');
    final competitor = createPort('/dev/tnt0');

    expect(await owner.openRead(), isTrue, reason: lastReason);

    expect(await competitor.openRead(), isFalse, reason: lastReason);
    expect(lastError, equals(EBUSY));
    expect(
      competitor.isOpen,
      isFalse,
      reason: 'a rejected open must not leave the port open',
    );

    expect(await owner.close(), isTrue, reason: lastReason);

    // The device is usable again once the owner released it.
    expect(await competitor.openRead(), isTrue, reason: lastReason);
    expect(await competitor.close(), isTrue, reason: lastReason);
  });
}
