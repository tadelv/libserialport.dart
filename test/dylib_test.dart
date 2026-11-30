import 'package:libserialport/libserialport.dart';
import 'package:test/test.dart';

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
}
