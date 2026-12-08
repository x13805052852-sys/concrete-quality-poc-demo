"""验证独立评测的划分和结果统计，用测试预测替代模型计算。"""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


spec = importlib.util.spec_from_file_location("vision_check", Path(__file__).with_name("vision-check.py"))
vision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vision)


class VisionEvaluationTests(unittest.TestCase):
    def test_holdout_records_wet_as_dry_and_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("train", "wet", "uncertain"):
                (root / f"{name}.jpg").write_bytes(name.encode())
            manifest = root / "split.csv"
            manifest.write_text("batch_id,image,label,split\na,train.jpg,NORMAL,train\nb,wet.jpg,WET,test\nc,uncertain.jpg,WET,test\n")

            class FixtureModel:
                def predict(self, *, source, **kwargs):
                    confidence = 0.95 if Path(source).name == "wet.jpg" else 0.3
                    return [SimpleNamespace(names={0: "normal", 1: "dry", 2: "wet"},
                                            probs=SimpleNamespace(top1=1, top1conf=confidence))]

            report = vision.evaluate(FixtureModel(), vision.load_test_images(manifest), 0.7)
            self.assertEqual(report["batches"], 2)
            self.assertEqual(report["wetAsDry"], 1)
            self.assertEqual(report["reviewCount"], 1)
            self.assertEqual(report["perClass"]["WET"]["recall"], 0)

    def test_rejects_repeated_batches_and_identical_images_across_splits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "train.jpg").write_bytes(b"original")
            (root / "copy.jpg").write_bytes(b"original")
            manifest = root / "split.csv"
            header = "batch_id,image,label,split\na,train.jpg,NORMAL,train\n"
            manifest.write_text(header + "a,copy.jpg,WET,test\n")
            with self.assertRaisesRegex(ValueError, "批次跨划分"):
                vision.load_test_images(manifest)
            manifest.write_text(header + "b,copy.jpg,WET,test\n")
            with self.assertRaisesRegex(ValueError, "重复原图"):
                vision.load_test_images(manifest)


if __name__ == "__main__":
    unittest.main()
