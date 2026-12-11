"""Headless app test: the Model Performance page shows global SHAP importance after the opt-in click."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAVE_SHAP = importlib.util.find_spec("shap") is not None
REAL = (HAVE_SHAP and (ROOT / "models" / "firewall_pipeline.joblib").is_file()
        and (ROOT / "data" / "processed" / "test.csv").is_file())


@unittest.skipUnless(REAL, "needs shap, the model and data/processed/test.csv")
class GlobalShapAppTests(unittest.TestCase):
    def test_model_performance_global_importance(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(ROOT / "src" / "app.py"), default_timeout=180).run()
        self.assertFalse(at.exception)
        at.sidebar.radio[0].set_value("Model Performance").run()
        self.assertFalse(at.exception)
        at.button(key="gs_compute").click().run()
        self.assertFalse(at.exception)
        captions = " ".join(str(c.value) for c in at.caption)
        self.assertIn("rows sampled with seed 42", captions)


if __name__ == "__main__":
    unittest.main()
