import unittest

from test_reader_native import executed


class ReaderEvidenceTests(unittest.TestCase):
    def events(self):
        return [
            [{'event': 'test.startedProcess', 'params': {}}],
            {'type': 'testStart', 'test': {'id': 1}},
            {'type': 'testDone', 'testID': 1, 'result': 'success', 'hidden': False, 'skipped': False},
            {'type': 'done', 'success': True},
        ]

    def test_actual_flutter_control_messages_are_allowed(self):
        self.assertTrue(executed(self.events()))

    def test_empty_skipped_and_unfinished_are_not_passes(self):
        events = self.events()
        events[2]['skipped'] = True
        self.assertFalse(executed(events))
        self.assertFalse(executed([]))
        self.assertFalse(executed(self.events()[:-1]))
        events = self.events()
        events.insert(-1, {'type': 'testStart', 'test': {'id': 2}})
        self.assertFalse(executed(events))

    def test_failed_run_or_error_is_not_a_pass(self):
        events = self.events()
        events[-1]['success'] = False
        self.assertFalse(executed(events))
        events = self.events()
        events.insert(-1, {'type': 'error', 'error': 'native failure'})
        self.assertFalse(executed(events))


if __name__ == '__main__':
    unittest.main()
