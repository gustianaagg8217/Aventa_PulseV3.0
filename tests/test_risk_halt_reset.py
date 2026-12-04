import unittest

import aventa_pulse as core


class RiskHaltResetTests(unittest.TestCase):
    def test_reset_requires_a_recovered_temporary_floating_loss_halt(self):
        self.assertTrue(core._can_reset_temporary_risk_halt(
            "batas floating loss", []
        ))
        self.assertFalse(core._can_reset_temporary_risk_halt(
            "batas floating loss", ["batas floating loss"]
        ))
        self.assertFalse(core._can_reset_temporary_risk_halt(
            "batas rugi harian", []
        ))


if __name__ == "__main__":
    unittest.main()
