"""Stage 2 verification suite for the PuneSync ML pipeline.

Verifies:
  1. Both CSV datasets generate with expected shapes and zero NaNs.
  2. Both .joblib artifacts exist and load cleanly.
  3. Sample inference returns realistic predictions:
       - 09:15 weekday delay at Bhumkar Chowk >> 14:00 Sunday delay
       - Rush-hour feeder 115P class probabilities sum to 1.0
"""

import os
import sys
import unittest

# Ensure `backend/` is importable.
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from ml.generate_dataset import (  # noqa: E402
    CHOKES_CSV,
    PMPML_CSV,
    generate_all_datasets,
    corridor_index_map,
    route_index_map,
)
from ml.train_models import (  # noqa: E402
    ensure_models_trained,
    load_choke_model,
    load_pmpml_model,
    CHOKES_FEATURE_COLS,
    PMPML_FEATURE_COLS,
    CHOKES_MODEL_PATH,
    PMPML_MODEL_PATH,
)

import pandas as pd


class TestStage2Datasets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.choke_df, cls.pmpml_df = generate_all_datasets()

    def test_choke_csv_shape_and_columns(self):
        self.assertEqual(self.choke_df.shape, (10_000, 8))
        expected = {
            "corridor_idx",
            "hour",
            "minute_bucket",
            "day_of_week",
            "is_weekend",
            "active_diversions",
            "is_raining",
            "delay_mins",
        }
        self.assertEqual(set(self.choke_df.columns), expected)

    def test_pmpml_csv_shape_and_columns(self):
        self.assertEqual(self.pmpml_df.shape, (8_000, 7))
        expected = {
            "route_idx",
            "hour",
            "day_of_week",
            "is_weekend",
            "headway_mins",
            "is_raining",
            "crowd_label",
        }
        self.assertEqual(set(self.pmpml_df.columns), expected)

    def test_no_nans(self):
        self.assertEqual(self.choke_df.isna().sum().sum(), 0)
        self.assertEqual(self.pmpml_df.isna().sum().sum(), 0)

    def test_choke_feature_ranges(self):
        self.assertTrue((self.choke_df["corridor_idx"] >= 0).all())
        self.assertTrue((self.choke_df["corridor_idx"] < 4).all())
        self.assertTrue((self.choke_df["hour"] >= 0).all())
        self.assertTrue((self.choke_df["hour"] <= 23).all())
        self.assertTrue(set(self.choke_df["minute_bucket"].unique()).issubset({0, 15, 30, 45}))
        self.assertTrue((self.choke_df["day_of_week"] >= 0).all())
        self.assertTrue((self.choke_df["day_of_week"] <= 6).all())
        self.assertTrue(self.choke_df["is_weekend"].isin([0, 1]).all())
        self.assertTrue((self.choke_df["active_diversions"] >= 0).all())
        self.assertTrue((self.choke_df["active_diversions"] <= 3).all())
        self.assertTrue(self.choke_df["is_raining"].isin([0, 1]).all())
        self.assertTrue((self.choke_df["delay_mins"] >= 0).all())

    def test_pmpml_feature_ranges(self):
        self.assertTrue((self.pmpml_df["route_idx"] >= 0).all())
        self.assertTrue((self.pmpml_df["route_idx"] < 4).all())
        self.assertTrue((self.pmpml_df["hour"] >= 0).all())
        self.assertTrue((self.pmpml_df["hour"] <= 23).all())
        self.assertTrue((self.pmpml_df["day_of_week"] >= 0).all())
        self.assertTrue((self.pmpml_df["day_of_week"] <= 6).all())
        self.assertTrue(self.pmpml_df["is_weekend"].isin([0, 1]).all())
        self.assertTrue(self.pmpml_df["is_raining"].isin([0, 1]).all())
        self.assertTrue(self.pmpml_df["crowd_label"].isin([0, 1, 2]).all())

    def test_deterministic_regeneration(self):
        """Regenerating produces identical CSVs (seed=42)."""
        df1 = self.choke_df.copy()
        df2 = generate_all_datasets()[0]
        pd.testing.assert_frame_equal(df1.reset_index(drop=True), df2.reset_index(drop=True))


class TestStage2Artifacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_models_trained()

    def test_joblib_artifacts_exist(self):
        self.assertTrue(os.path.isfile(CHOKES_MODEL_PATH), "choke_delay_model.joblib missing")
        self.assertTrue(os.path.isfile(PMPML_MODEL_PATH), "pmpml_crowd_model.joblib missing")

    def test_artifacts_load_cleanly(self):
        choke_model, choke_meta = load_choke_model()
        pmpml_model, pmpml_meta = load_pmpml_model()
        self.assertIsNotNone(choke_model)
        self.assertIsNotNone(pmpml_model)
        self.assertIn("metrics", choke_meta)
        self.assertIn("metrics", pmpml_meta)

    def test_corridor_and_route_mappings_match_stage1(self):
        corridor_ids, corridor_idx = corridor_index_map()
        route_numbers, route_idx = route_index_map()
        self.assertEqual(len(corridor_ids), 4)
        self.assertEqual(len(route_numbers), 4)
        self.assertIn("corridor_pune_mumbai_bypass", corridor_idx)
        self.assertIn("corridor_ganeshkhind_road", corridor_idx)
        self.assertIn("corridor_kharadi_bypass", corridor_idx)
        self.assertIn("corridor_sinhagad_road", corridor_idx)
        self.assertIn("115P", route_idx)
        self.assertIn("204", route_idx)
        self.assertIn("158", route_idx)
        self.assertIn("333", route_idx)


class TestStage2Inference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_models_trained()
        cls.choke_model, cls.choke_meta = load_choke_model()
        cls.pmpml_model, cls.pmpml_meta = load_pmpml_model()
        _, cls.corridor_idx = corridor_index_map()
        _, cls.route_idx = route_index_map()

    def test_bhumkar_peak_vs_sunday_offpeak(self):
        """09:15 weekday delay at Bhumkar Chowk >> 14:00 Sunday delay."""
        bhumkar_idx = self.corridor_idx["corridor_pune_mumbai_bypass"]

        # 09:15 Tuesday (weekday, morning peak)
        peak_row = pd.DataFrame(
            [
                {
                    "corridor_idx": bhumkar_idx,
                    "hour": 9,
                    "minute_bucket": 15,
                    "day_of_week": 1,
                    "is_weekend": 0,
                    "active_diversions": 0,
                    "is_raining": 0,
                }
            ],
            columns=CHOKES_FEATURE_COLS,
        )
        peak_delay = float(self.choke_model.predict(peak_row)[0])

        # 14:00 Sunday (off-peak, weekend reduction)
        off_row = pd.DataFrame(
            [
                {
                    "corridor_idx": bhumkar_idx,
                    "hour": 14,
                    "minute_bucket": 0,
                    "day_of_week": 6,
                    "is_weekend": 1,
                    "active_diversions": 0,
                    "is_raining": 0,
                }
            ],
            columns=CHOKES_FEATURE_COLS,
        )
        off_delay = float(self.choke_model.predict(off_row)[0])

        self.assertGreater(peak_delay, off_delay, f"Peak {peak_delay} not > off-peak {off_delay}")
        # Expect a clearly significant gap (rush vs weekend off-peak).
        self.assertGreater(peak_delay - off_delay, 5.0, "Peak/off-peak gap too small")

    def test_rush_hour_115p_probabilities_sum_to_one(self):
        """Rush-hour feeder 115P returns valid class probabilities summing to 1.0."""
        route_115p_idx = self.route_idx["115P"]

        # 09:00 Tuesday rush hour, peak headway (10), not raining.
        rush_row = pd.DataFrame(
            [
                {
                    "route_idx": route_115p_idx,
                    "hour": 9,
                    "day_of_week": 1,
                    "is_weekend": 0,
                    "headway_mins": 10,
                    "is_raining": 0,
                }
            ],
            columns=PMPML_FEATURE_COLS,
        )
        proba = self.pmpml_model.predict_proba(rush_row)[0]
        self.assertAlmostEqual(float(proba.sum()), 1.0, places=6)
        self.assertEqual(len(proba), 3)
        self.assertTrue((proba >= 0).all())

    def test_packed_more_likely_in_rush_than_offpeak(self):
        """Crowd model should rank 'packed' higher in rush hour than off-peak."""
        route_idx_val = self.route_idx["115P"]

        rush_row = pd.DataFrame(
            [
                {
                    "route_idx": route_idx_val,
                    "hour": 9,
                    "day_of_week": 1,
                    "is_weekend": 0,
                    "headway_mins": 10,
                    "is_raining": 0,
                }
            ],
            columns=PMPML_FEATURE_COLS,
        )
        off_row = pd.DataFrame(
            [
                {
                    "route_idx": route_idx_val,
                    "hour": 14,
                    "day_of_week": 6,
                    "is_weekend": 1,
                    "headway_mins": 25,
                    "is_raining": 0,
                }
            ],
            columns=PMPML_FEATURE_COLS,
        )
        rush_proba = self.pmpml_model.predict_proba(rush_row)[0]
        off_proba = self.pmpml_model.predict_proba(off_row)[0]
        # packed = class index 2
        self.assertGreater(rush_proba[2], off_proba[2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
