import 'dart:async';
import 'dart:ffi';
import 'dart:io';

import 'package:libserialport/libserialport.dart';
import 'package:test/test.dart';

void main() {
  final shimPath = Platform.environment['LIBSERIALPORT_READER_TEST_SHIM'];
  if (shimPath == null) {
    test('native reader tests require a shim', () {},
        skip: 'Run python3 tool/test_reader_native.py');
    return;
  }
  final shim = DynamicLibrary.open(shimPath);
  final calls = shim
      .lookupFunction<Uint32 Function(), int Function()>('reader_test_calls');
  final active = shim
      .lookupFunction<Uint32 Function(), int Function()>('reader_test_active');
  final timeout = shim
      .lookupFunction<Uint32 Function(), int Function()>('reader_test_timeout');

  final release = shim
      .lookupFunction<Void Function(), void Function()>('reader_test_release');

  Future<void> startedAfter(int before) async {
    final deadline = Stopwatch()..start();
    while (calls() <= before) {
      if (deadline.elapsed > const Duration(seconds: 2)) {
        fail('Native reader did not start');
      }
      await Future<void>.delayed(const Duration(milliseconds: 1));
    }
  }

  test('default timeout joins a started worker while paused', () async {
    final before = calls();
    final reader = SerialPortReader(SerialPort.fromAddress(1));
    final subscription = reader.stream.listen((_) {});
    try {
      await startedAfter(before);
      expect(timeout(), 500);
      expect(active(), 1);
      subscription.pause();
      var closed = false;
      final closing = reader.close().then((_) => closed = true);
      await Future<void>.delayed(Duration.zero);
      expect(closed, isFalse,
          reason: 'NATIVE_CLOSE_RETURNED_BEFORE_WORKER_EXIT');
      release();
      await closing.timeout(const Duration(seconds: 2));
      expect(active(), 0);
      await reader.close();
    } finally {
      release();
      await reader.close();
      await subscription.cancel();
    }
  });

  test('overflow timeout never becomes native zero', () async {
    final before = calls();
    SerialPortReader? reader;
    StreamSubscription? subscription;
    try {
      reader =
          SerialPortReader(SerialPort.fromAddress(1), timeout: 0x100000000);
      subscription = reader.stream.listen((_) {});
      await startedAfter(before);
      expect(timeout(), isNot(0), reason: 'NATIVE_TIMEOUT_OVERFLOW');
      fail('An overflow timeout was accepted');
    } on ArgumentError {
      expect(calls(), before);
    } finally {
      release();
      await reader?.close();
      await subscription?.cancel();
    }
  });
}
