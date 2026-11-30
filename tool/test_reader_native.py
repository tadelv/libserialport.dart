import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def executed(events):
    events = [event for event in events if isinstance(event, dict)]
    started = {e['test']['id'] for e in events if e.get('type') == 'testStart'}
    finished = {e['testID'] for e in events if e.get('type') == 'testDone'}
    results = [e for e in events if e.get('type') == 'testDone' and not e.get('hidden')]
    completions = [e for e in events if e.get('type') == 'done']
    return (bool(results) and started == finished and bool(completions)
            and completions[-1].get('success') is True
            and not any(e.get('type') == 'error' for e in events)
            and all(e.get('result') == 'success' and e.get('skipped') is False for e in results))


def run(root, control):
    build = root / 'build/native-reader'
    build.mkdir(parents=True, exist_ok=True)
    library = build / ('reader_shim.dylib' if sys.platform == 'darwin' else 'reader_shim.so')
    subprocess.run([os.environ.get('CC', 'cc'), '-std=c11',
                    '-dynamiclib' if sys.platform == 'darwin' else '-shared', '-fPIC',
                    str(root / 'test/native/reader_shim.c'), '-o', str(library)], check=True)
    command = ['flutter', 'test', '--no-pub', '--machine', '--concurrency=1']
    if control:
        command += ['test/reader_native_test.dart', '--plain-name', 'default timeout joins a started worker while paused']
    else:
        command += ['test/reader_test.dart', 'test/reader_native_test.dart']
    result = subprocess.run(command, cwd=root, env={**os.environ,
                            'LIBSERIALPORT_PATH': str(library),
                            'LIBSERIALPORT_READER_TEST_SHIM': str(library)},
                            capture_output=True, text=True, timeout=180)
    print(result.stdout, end='')
    print(result.stderr, end='', file=sys.stderr)
    if result.returncode:
        return result.returncode
    events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if not executed(events):
        print('Native reader tests were skipped, empty, or incomplete', file=sys.stderr)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--unguarded', action='store_true')
    parser.add_argument('--valid-control', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if not args.unguarded:
        return run(root, args.valid_control)
    with tempfile.TemporaryDirectory(prefix='reader-timeout-probe-') as directory:
        fixture = Path(directory) / 'library'
        shutil.copytree(root, fixture, ignore=shutil.ignore_patterns('.git', '.dart_tool', 'build', '__pycache__'))
        reader = fixture / 'lib/src/reader.dart'
        source = reader.read_text()
        guard = "RangeError.checkValueInInterval(_timeout, 1, 0xfffffffe, 'timeout');"
        if source.count(guard) != 1:
            raise ValueError('Timeout mutation must replace exactly one guard')
        reader.write_text(source.replace(guard, "if (_timeout <= 0) throw ArgumentError.value(_timeout, 'timeout');", 1))
        config = json.loads((root / '.dart_tool/package_config.json').read_text())
        for package in config['packages']:
            if package['name'] == 'libserialport':
                package['rootUri'] = fixture.as_uri() + '/'
        (fixture / '.dart_tool').mkdir()
        (fixture / '.dart_tool/package_config.json').write_text(json.dumps(config))
        shutil.copy2(root / '.dart_tool/package_graph.json', fixture / '.dart_tool/package_graph.json')
        return run(fixture, args.valid_control)


if __name__ == '__main__':
    sys.exit(main())
