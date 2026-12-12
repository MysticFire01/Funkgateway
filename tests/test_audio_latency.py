import json
import unittest

from funkgateway.audio_latency import (
    AudioLatencyConfig,
    get_audio_latency,
    set_audio_latency,
)


class AudioLatencyTests(unittest.TestCase):

    def setUp(self):
        self.previous = get_audio_latency()

    def tearDown(self):
        set_audio_latency(self.previous)

    def test_default_values(self):
        cfg = AudioLatencyConfig()
        self.assertEqual(cfg.sounddevice_input(), "low")
        self.assertEqual(cfg.sounddevice_output(), "low")
        self.assertEqual(cfg.parec_latency_ms(), 60)
        self.assertEqual(cfg.pacat_latency_ms(), 60)

    def test_sounddevice_high(self):
        cfg = AudioLatencyConfig.from_dict({
            "sd_input_mode": "high",
            "sd_output_mode": "high",
        })
        self.assertEqual(cfg.sounddevice_input(), "high")
        self.assertEqual(cfg.sounddevice_output(), "high")

    def test_custom_sounddevice_conversion(self):
        cfg = AudioLatencyConfig.from_dict({
            "sd_input_mode": "custom",
            "sd_input_ms": 25,
            "sd_output_mode": "custom",
            "sd_output_ms": 80,
        })
        self.assertAlmostEqual(cfg.sounddevice_input(), 0.025)
        self.assertAlmostEqual(cfg.sounddevice_output(), 0.080)

    def test_custom_pulse_arguments(self):
        cfg = AudioLatencyConfig.from_dict({
            "parec_mode": "custom",
            "parec_ms": 30,
            "pacat_mode": "custom",
            "pacat_ms": 45,
        })
        self.assertEqual(cfg.parec_argument(), "--latency-msec=30")
        self.assertEqual(cfg.pacat_argument(), "--latency-msec=45")

    def test_invalid_values(self):
        for value in (0, -10, 1001, None, True, "invalid"):
            with self.subTest(value=value):
                cfg = AudioLatencyConfig.from_dict({
                    "sd_input_ms": value,
                    "parec_ms": value,
                    "pacat_ms": value,
                })
                self.assertEqual(cfg.sd_input_ms, 60)
                self.assertEqual(cfg.parec_ms, 60)
                self.assertEqual(cfg.pacat_ms, 60)

    def test_invalid_modes(self):
        cfg = AudioLatencyConfig.from_dict({
            "sd_input_mode": "invalid",
            "sd_output_mode": None,
            "parec_mode": "high",
            "pacat_mode": "low",
        })
        self.assertEqual(cfg.sd_input_mode, "low")
        self.assertEqual(cfg.sd_output_mode, "low")
        self.assertEqual(cfg.parec_mode, "default")
        self.assertEqual(cfg.pacat_mode, "default")

    def test_boundary_values(self):
        cfg = AudioLatencyConfig.from_dict({
            "parec_mode": "custom",
            "parec_ms": 10,
            "pacat_mode": "custom",
            "pacat_ms": 1000,
        })
        self.assertEqual(cfg.parec_latency_ms(), 10)
        self.assertEqual(cfg.pacat_latency_ms(), 1000)

    def test_inactive_custom_values_preserved(self):
        cfg = AudioLatencyConfig.from_dict({
            "sd_input_mode": "low",
            "sd_input_ms": 35,
            "parec_mode": "default",
            "parec_ms": 30,
        })
        self.assertEqual(cfg.sounddevice_input(), "low")
        self.assertEqual(cfg.sd_input_ms, 35)
        self.assertEqual(cfg.parec_latency_ms(), 60)
        self.assertEqual(cfg.parec_ms, 30)

    def test_complete_json_roundtrip(self):
        original = AudioLatencyConfig.from_dict({
            "sd_input_mode": "custom",
            "sd_input_ms": 25,
            "sd_output_mode": "high",
            "sd_output_ms": 85,
            "parec_mode": "custom",
            "parec_ms": 30,
            "pacat_mode": "default",
            "pacat_ms": 120,
        })
        encoded = json.dumps(original.to_dict())
        restored = AudioLatencyConfig.from_dict(json.loads(encoded))
        self.assertEqual(restored, original)

    def test_global_configuration(self):
        before = get_audio_latency()
        updated = set_audio_latency({
            "parec_mode": "custom",
            "parec_ms": 35,
        })
        self.assertEqual(get_audio_latency(), updated)
        self.assertEqual(updated.parec_latency_ms(), 35)
        self.assertIsNot(before, updated)

    def test_missing_configuration(self):
        self.assertEqual(
            AudioLatencyConfig.from_dict(None),
            AudioLatencyConfig(),
        )


if __name__ == "__main__":
    unittest.main()
