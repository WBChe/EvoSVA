import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from assertion_analysis import aggregate_patterns, extract_generation_metadata


class AssertionAnalysisTest(unittest.TestCase):
    def test_extract_generation_metadata(self):
        sva = """
module checker(input wire clk, reset, accept, data, next_data);
  a_update: assert property (@(posedge clk) disable iff(reset)
    accept |=> data == $past(next_data));
  c_accept: cover property (@(posedge clk) disable iff(reset) accept);
endmodule
"""
        metadata = extract_generation_metadata(
            sva,
            {"metric_target": "checker_proof", "report_response": "strengthen proof-core usage"},
        )
        assertion = metadata["assertions"][0]
        self.assertEqual(assertion["name"], "a_update")
        self.assertEqual(assertion["qualified_name"], "checker.a_update")
        self.assertEqual(assertion["checker_module"], "checker")
        self.assertEqual(assertion["pattern_class"], "causal_next_state")
        self.assertEqual(assertion["temporal_style"], "nonoverlapped_transition")
        self.assertIn("data", assertion["signals"])
        self.assertIn("checker_proof", assertion["target_metrics"])
        self.assertEqual(metadata["covers"][0]["name"], "c_accept")

    def test_named_property_is_expanded(self):
        sva = """
module checker(input wire clk, reset, enable, state);
  property p_state_update;
    @(posedge clk) disable iff(reset) enable |=> state;
  endproperty
  a_state_update: assert property (p_state_update);
endmodule
"""
        assertion = extract_generation_metadata(sva)["assertions"][0]
        self.assertEqual(assertion["property_reference"], "p_state_update")
        self.assertEqual(assertion["pattern_class"], "causal_next_state")
        self.assertIn("enable", assertion["signals"])

    def test_aggregate_patterns_records_metric_delta(self):
        candidates = [
            {
                "version": "v0.1",
                "role": "promoted",
                "scoring": {"score": 0.9, "checker_proof_norm": 0.8},
                "assertion_analysis": [
                    {
                        "pattern_class": "causal_next_state",
                        "result": "proven",
                        "vacuity_risk": False,
                        "proof_cost_class": "normal",
                        "scope_class": "module_local",
                        "target_metrics": ["checker_proof"],
                    }
                ],
            },
            {
                "version": "v0.2",
                "role": "non_promoted_pass",
                "scoring": {"score": 0.7, "checker_proof_norm": 0.4},
                "assertion_analysis": [],
            },
            {
                "version": "v0.3",
                "role": "non_promoted_pass",
                "scoring": {"score": 0.8, "checker_proof_norm": 0.6},
                "assertion_analysis": [
                    {
                        "pattern_class": "causal_next_state",
                        "result": "proven",
                        "vacuity_risk": False,
                        "proof_cost_class": "normal",
                        "scope_class": "module_local",
                        "target_metrics": ["checker_proof"],
                    }
                ],
            },
        ]
        evidence = aggregate_patterns(candidates)
        causal = evidence[0]
        self.assertEqual(causal["comparison_role"], "differentiating_pattern")
        self.assertEqual(causal["comparative_metric_effect"]["score"]["delta"], 0.15)
        self.assertEqual(
            causal["comparative_metric_effect"]["checker_proof_norm"]["delta"],
            0.3,
        )


if __name__ == "__main__":
    unittest.main()
