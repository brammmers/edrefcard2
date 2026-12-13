"""Every built-in controller template has a name for players."""
import unittest

from scripts.bindingsData import supportedDevices
from scripts.device_names import LEGACY_NAMES, legacy_name, readable


class DeviceNamesTests(unittest.TestCase):
    def test_every_template_has_a_name(self):
        missing = sorted(k for k in supportedDevices if k != 'Keyboard' and k not in LEGACY_NAMES)
        self.assertEqual(missing, [], 'add these keys to scripts/device_names.py')

    def test_names_are_distinct(self):
        names = [n.lower() for n in LEGACY_NAMES.values()]
        self.assertEqual(len(names), len(set(names)))

    def test_unknown_key_stays_readable(self):
        self.assertEqual(legacy_name('SaitekX99'), 'Saitek X99')
        self.assertEqual(readable('VKB-Gladiator-NXT'), 'VKB Gladiator NXT')
        self.assertEqual(legacy_name('T-Rudder'), 'Thrustmaster T.Flight Rudder Pedals')


if __name__ == '__main__':
    unittest.main()
