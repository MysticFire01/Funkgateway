"""Regression tests for independent VoIP transmission sessions."""

import unittest

from funkgateway.voip_tx_session import VoipTxSession


class VoipTxSessionTests(unittest.TestCase):

    def setUp(self):
        self.session = VoipTxSession()

    def test_initial_state(self):
        s = self.session
        self.assertFalse(s.active)
        self.assertEqual(s.phase, "idle")
        self.assertFalse(s.audio_active)
        self.assertIsNone(s.deadline)
        self.assertIsNone(s.started_at)
        self.assertEqual(s.platforms, set())

    def test_begin_speech(self):
        s = self.session
        s.begin({"teamspeak"}, 10.0)
        self.assertTrue(s.active)
        self.assertTrue(s.audio_active)
        self.assertEqual(s.phase, "speech")
        self.assertEqual(s.started_at, 10.0)
        self.assertEqual(s.platforms, {"teamspeak"})

    def test_no_roger_during_speech(self):
        s = self.session
        s.begin({"frn"}, 10.0)
        self.assertFalse(s.wait_for_roger(11.0, 250))
        self.assertFalse(s.start_roger())
        self.assertEqual(s.phase, "speech")

    def test_roger_delay(self):
        s = self.session
        s.begin({"mumble_native"}, 10.0)
        s.silence()
        self.assertTrue(s.wait_for_roger(11.0, 250))
        self.assertFalse(s.due(11.249))
        self.assertTrue(s.due(11.250))

    def test_complete_session(self):
        s = self.session
        s.begin({"zello"}, 10.0)
        s.silence()
        self.assertTrue(s.wait_for_roger(11.0, 250))
        self.assertTrue(s.due(11.250))
        self.assertTrue(s.start_roger())
        self.assertEqual(s.phase, "roger")
        self.assertTrue(s.finish_roger(12.0, 150))
        self.assertEqual(s.phase, "tail")
        self.assertFalse(s.due(12.149))
        self.assertTrue(s.due(12.150))
        s.reset()
        self.assertFalse(s.active)

    def test_resume_during_waiting(self):
        s = self.session
        s.begin({"teamspeak"}, 10.0)
        s.silence()
        s.wait_for_roger(11.0, 250)
        token = s.generation
        self.assertTrue(s.resume({"teamspeak"}))
        self.assertFalse(s.valid_generation(token))
        self.assertEqual(s.phase, "speech")
        self.assertIsNone(s.deadline)
        self.assertTrue(s.audio_active)

    def test_resume_during_roger(self):
        s = self.session
        s.begin({"frn"}, 10.0)
        s.silence()
        s.wait_for_roger(11.0, 0)
        s.start_roger()
        token = s.generation
        self.assertTrue(s.resume({"frn"}))
        self.assertFalse(s.valid_generation(token))
        self.assertFalse(s.finish_roger(12.0, 150))
        self.assertEqual(s.phase, "speech")

    def test_resume_during_tail(self):
        s = self.session
        s.begin({"zello"}, 10.0)
        s.silence()
        s.wait_for_roger(11.0, 0)
        s.start_roger()
        s.finish_roger(12.0, 150)
        token = s.generation
        self.assertTrue(s.resume({"zello"}))
        self.assertFalse(s.valid_generation(token))
        self.assertFalse(s.due(20.0))
        self.assertEqual(s.phase, "speech")

    def test_multiple_platforms(self):
        s = self.session
        s.begin({"teamspeak"}, 10.0)
        s.resume({"mumble_native", "frn"})
        s.resume({"zello", "mumble_external"})
        self.assertEqual(s.platforms, {
            "teamspeak", "mumble_native",
            "mumble_external", "frn", "zello",
        })

    def test_original_start_time_preserved(self):
        s = self.session
        s.begin({"teamspeak"}, 10.0)
        s.silence()
        s.wait_for_roger(11.0, 250)
        s.resume({"frn"})
        self.assertEqual(s.started_at, 10.0)

    def test_reset_in_all_phases(self):
        for phase in ("speech", "waiting", "roger", "tail"):
            with self.subTest(phase=phase):
                s = VoipTxSession()
                s.begin({"teamspeak"}, 10.0)

                if phase != "speech":
                    s.silence()
                    s.wait_for_roger(11.0, 0)

                if phase in ("roger", "tail"):
                    s.start_roger()

                if phase == "tail":
                    s.finish_roger(12.0, 150)

                self.assertEqual(s.phase, phase)
                token = s.generation
                s.reset()

                self.assertFalse(s.active)
                self.assertFalse(s.audio_active)
                self.assertFalse(s.valid_generation(token))
                self.assertFalse(s.due(100.0))
                self.assertIsNone(s.started_at)
                self.assertIsNone(s.deadline)
                self.assertEqual(s.platforms, set())

    def test_idle_cannot_resume(self):
        s = self.session
        self.assertFalse(s.resume({"frn"}))
        self.assertFalse(s.start_roger())
        self.assertFalse(s.finish_roger(10.0, 150))
        self.assertFalse(s.wait_for_roger(10.0, 250))
        self.assertFalse(s.active)

    def test_zero_and_negative_delay(self):
        for delay in (0, -50):
            with self.subTest(delay=delay):
                s = VoipTxSession()
                s.begin({"frn"}, 10.0)
                s.silence()
                s.wait_for_roger(11.0, delay)
                self.assertTrue(s.due(11.0))
                s.start_roger()
                s.finish_roger(12.0, delay)
                self.assertTrue(s.due(12.0))

    def test_old_generation_after_new_session(self):
        s = self.session
        s.begin({"teamspeak"}, 10.0)
        old_token = s.generation
        s.reset()
        s.begin({"zello"}, 20.0)
        self.assertFalse(s.valid_generation(old_token))
        self.assertTrue(s.valid_generation(s.generation))
        self.assertEqual(s.platforms, {"zello"})
        self.assertEqual(s.started_at, 20.0)

    def test_waiting_deadline_not_extended(self):
        s = self.session
        s.begin({"frn"}, 10.0)
        s.silence()
        s.wait_for_roger(11.0, 250)
        self.assertFalse(s.wait_for_roger(11.1, 250))
        self.assertEqual(s.deadline, 11.250)


if __name__ == "__main__":
    unittest.main()
