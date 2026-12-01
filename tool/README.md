# Native reader proof

```sh
flutter pub get
python3 -B -m unittest discover -s tool -p test_reader_evidence.py
python3 tool/test_reader_native.py
```

The runner compiles a bounded native C shim and executes the timeout-boundary and reader lifecycle tests without physical serial devices. A started native read stays active until the test releases it, so paused shutdown must join the worker before completing.

Only the runner opts into the shim tests: it sets `LIBSERIALPORT_READER_TEST_SHIM` and `LIBSERIALPORT_PATH` to the compiled shim. Without the dedicated variable, ordinary test discovery reports the shim suite as skipped before loading any library, regardless of `LIBSERIALPORT_PATH`. CI checks discovery with that general variable both absent and pointing at a nonexistent file; its reader-name filter leaves the legacy tty0tty tests for their own fixture. The dedicated runner still rejects skipped, empty or incomplete test runs.

`--unguarded` restores the old timeout validation only in a temporary copy. That run must fail with `NATIVE_TIMEOUT_OVERFLOW` and `Actual: <0>`: the unsigned FFI argument really became zero. `--unguarded --valid-control` runs the adjacent default-timeout shutdown case and must pass. The original source and pub cache are unchanged.

The dedicated workflow runs on every PR target. Its native-shim proof does not certify real hardware, every platform, or the separate legacy general workflow.
