import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import iterate_sva


class SkillUpdateGateTest(unittest.TestCase):
    def test_requires_substantive_evidence_backed_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / "SKILL.md"
            task = root / "task.json"
            history = root / "history.json"
            skill.write_text("changed skill\n", encoding="utf-8")
            task.write_text(json.dumps({
                "status": "pending",
                "skill_sha256_before": "old",
                "required_inputs": ["r1.json", "r2.json"],
            }), encoding="utf-8")
            history.write_text(json.dumps({
                "major_rounds": [{"major_version": "v0", "skill_updated": False}],
            }), encoding="utf-8")

            originals = (
                iterate_sva.skill_update_path,
                iterate_sva.skill_path,
                iterate_sva.history_path,
            )
            iterate_sva.skill_update_path = lambda design, base: task
            iterate_sva.skill_path = lambda: skill
            iterate_sva.history_path = lambda design: history
            try:
                with self.assertRaises(SystemExit):
                    iterate_sva.acknowledge_skill_update(
                        "design", 0, "short", "checker_proof",
                        "short", "short", "r1.json",
                    )
                iterate_sva.acknowledge_skill_update(
                    "design",
                    0,
                    "Complete causal transitions improved proof while preserving broad formal coverage across candidate reports.",
                    "checker_proof,formal_coverage",
                    "Use complete causal transitions that connect control decisions to registered datapath updates.",
                    "Do not retain shallow local checks when reports show unchanged or reduced top-level formal coverage.",
                    "r1.json,r2.json",
                )
            finally:
                (
                    iterate_sva.skill_update_path,
                    iterate_sva.skill_path,
                    iterate_sva.history_path,
                ) = originals

            saved = json.loads(task.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(saved["evidence_references"], ["r1.json", "r2.json"])


if __name__ == "__main__":
    unittest.main()
