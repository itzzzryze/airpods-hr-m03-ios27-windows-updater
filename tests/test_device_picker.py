import json
import subprocess
import unittest
from unittest.mock import Mock
from device_picker import normalize_address, parse_devices, select_device


class DevicePickerTests(unittest.TestCase):
    def test_normalize_formats_and_reject_invalid_addresses(self):
        for address in ('020000000001', '02-00-00-00-00-01', '02:00:00:00:00:01'):
            self.assertEqual(normalize_address(address), '02:00:00:00:00:01')
        for address in ('', 'FF:FF:FF:FF:FF:FF', '000000000000', '02:00:00:00:00', '01:02-03:04:05:06'):
            with self.assertRaises(ValueError):
                normalize_address(address)

    def test_parse_deduplicate_and_ignore_unrelated_records(self):
        rows = [
            {'FriendlyName': 'Example buds', 'InstanceId': r'BTHENUM\DEV_020000000001\A'},
            {'FriendlyName': 'Duplicate', 'InstanceId': r'BTHENUM\DEV_020000000001\B'},
            {'FriendlyName': 'Service', 'InstanceId': r'BTHENUM\{00001101-0000-1000-8000-00805f9b34fb}\A'},
            {'FriendlyName': 'BLE', 'InstanceId': r'BTHLE\DEV_020000000002\A'},
        ]
        self.assertEqual(parse_devices(json.dumps(rows)), [('02:00:00:00:00:01', 'Example buds')])

    def test_single_record_and_unicode(self):
        row = {'FriendlyName': 'Example 音声\x1b', 'InstanceId': r'BTHENUM\DEV_020000000001\X'}
        self.assertEqual(parse_devices(json.dumps(row)), [('02:00:00:00:00:01', 'Example 音声')])

    def test_explicit_address_does_not_discover_or_prompt(self):
        discover, ask = Mock(), Mock()
        self.assertEqual(select_device('020000000001', discover=discover, ask=ask), '02:00:00:00:00:01')
        discover.assert_not_called(); ask.assert_not_called()

    def test_one_device_is_not_automatically_selected(self):
        with self.assertRaises(KeyboardInterrupt):
            select_device(discover=lambda: [('02:00:00:00:00:01', 'Example')], ask=lambda _: 'q', log=lambda _: None)

    def test_choose_one_of_multiple_devices(self):
        answers = iter(['0', '2'])
        result = select_device(discover=lambda: [('02:00:00:00:00:01', 'Example'), ('02:00:00:00:00:02', 'Example')], ask=lambda _: next(answers), log=lambda _: None)
        self.assertEqual(result, '02:00:00:00:00:02')

    def test_manual_fallback_on_discovery_error(self):
        discover = Mock(side_effect=subprocess.TimeoutExpired('powershell', 20))
        answers = iter(['m', 'invalid', 'm', '020000000001'])
        self.assertEqual(select_device(discover=discover, ask=lambda _: next(answers), log=lambda _: None), '02:00:00:00:00:01')


if __name__ == '__main__':
    unittest.main()
