"""Offline unit tests for the Harbourline strategy and bind nonce."""

import unittest

from bind import bind_nonce
from strategy import (
    build_candidates,
    candidate_score,
    exit_reason,
    favourite_edge,
    mppm_gamma10,
    plan_positions,
)

NOW = 1_800_000_000.0
RACE_END = NOW + 6 * 86400


def instrument(symbol, event, name, side):
    return {"symbol": symbol, "event_id": event, "name": name,
            "outcome_side": side, "asset_class": "prediction",
            "tradable": True, "close_only": False,
            "resolution_status": "open", "price_increment": "0.001"}


def market(yes, no, days=4.0, volume=200_000.0, spread=0.004):
    return {"prices": {"yes": yes, "no": no}, "ask_yes": yes + 0.002,
            "ask_no": no + 0.002, "spread": spread,
            "volume_24h": volume, "end_ts": NOW + days * 86400}


class StrategyTests(unittest.TestCase):
    def test_edge_is_small_and_mid_band(self):
        self.assertEqual(favourite_edge(0.5), 0.0)
        self.assertGreater(favourite_edge(0.85), favourite_edge(0.98))
        self.assertLess(favourite_edge(0.85), 0.02)

    def test_score_prefers_liquid_near_resolution(self):
        near = candidate_score(0.92, 3.0, 500_000)
        far = candidate_score(0.92, 30.0, 500_000)
        thin = candidate_score(0.92, 3.0, 5_000)
        self.assertGreater(near, far)
        self.assertGreater(near, thin)

    def test_candidates_pick_favourite_side_only(self):
        instruments = [
            instrument("A_YES.POLYMARKET", "evt_a", "Will A happen?", "yes"),
            instrument("A_NO.POLYMARKET", "evt_a", "Will A happen?", "no"),
            instrument("B_YES.POLYMARKET", "evt_b", "Will B happen?", "yes"),
            instrument("B_NO.POLYMARKET", "evt_b", "Will B happen?", "no"),
        ]
        markets = {"will a happen": market(0.08, 0.92),
                   "will b happen": market(0.55, 0.45)}
        found = build_candidates(instruments, markets, NOW, RACE_END)
        self.assertEqual([c.symbol for c in found], ["A_NO.POLYMARKET"])

    def test_candidates_reject_thin_and_wide(self):
        instruments = [instrument("A_NO.POLYMARKET", "evt_a", "Will A happen?", "no")]
        thin = {"will a happen": market(0.08, 0.92, volume=100.0)}
        wide = {"will a happen": market(0.08, 0.92, spread=0.05)}
        self.assertEqual(build_candidates(instruments, thin, NOW, RACE_END), [])
        self.assertEqual(build_candidates(instruments, wide, NOW, RACE_END), [])

    def test_plan_respects_gross_and_name_caps(self):
        instruments, markets = [], {}
        for i in range(30):
            name = f"Will event {i} happen?"
            instruments.append(instrument(f"E{i}_NO.POLYMARKET", f"evt_{i}", name, "no"))
            markets[f"will event {i} happen"] = market(0.08, 0.92)
        candidates = build_candidates(instruments, markets, NOW, RACE_END)
        plan = plan_positions(candidates, 100_000.0, set(), 0.0)
        total = sum(stake for _, stake in plan)
        self.assertLessEqual(total, 14_000.0 * 1.02)
        self.assertTrue(all(stake <= 1_000.0 for _, stake in plan))
        self.assertGreaterEqual(len(plan), 12)

    def test_plan_skips_held_and_full_budget(self):
        instruments = [instrument("A_NO.POLYMARKET", "evt_a", "Will A happen?", "no")]
        candidates = build_candidates(
            instruments, {"will a happen": market(0.08, 0.92)}, NOW, RACE_END)
        self.assertEqual(plan_positions(candidates, 100_000.0,
                                        {"A_NO.POLYMARKET"}, 0.0), [])
        self.assertEqual(plan_positions(candidates, 100_000.0, set(), 14_000.0), [])

    def test_exit_rules(self):
        self.assertEqual(exit_reason(0.90, 0.99), "take_profit")
        self.assertEqual(exit_reason(0.90, 0.70), "thesis_broken")
        self.assertIsNone(exit_reason(0.90, 0.93))
        self.assertIsNone(exit_reason(0.90, None))

    def test_mppm_punishes_variance(self):
        steady = mppm_gamma10([0.001] * 8)
        jumpy = mppm_gamma10([0.021, -0.019] * 4)  # same mean, far more variance
        self.assertGreater(steady, 0)
        self.assertLess(jumpy, steady)
        self.assertEqual(mppm_gamma10([-1.0] + [0.0] * 7), -100.0)

    def test_bind_nonce_shape(self):
        nonce = bind_nonce("predicted-predictions-week-01", "acct", "agt_x")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(nonce, bind_nonce("predicted-predictions-week-01",
                                           "acct", "agt_x"))


if __name__ == "__main__":
    unittest.main()
