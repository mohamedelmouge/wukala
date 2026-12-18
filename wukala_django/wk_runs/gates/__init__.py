"""Quality gates: small checks that run on a stage's output after the
model call and before the artifact is saved.

Three plug-in points per stage, registered in engine.PRE_HOOKS,
engine.GATES and engine.POST_GATES (post gates run after validation):

    hook(engine, run, stage, messages, ctx)            # before the model
    gate(engine, run, stage, output, messages, model,
         temperature, ctx) -> (output, model)          # after the model

`ctx` is a dict shared by the hooks and gates of one stage, so a hook can
stash what its gate needs (the live sources it found, for example).

Gates are ported one batch at a time from the original pipeline;
PORTING.md lists which are in and which are still missing. A gate that
needs the model calls engine._chat_with_fallback so it inherits the
fallback chain and the token accounting.
"""
from __future__ import annotations


def register_all(gates: dict, hooks: dict, post_gates: dict) -> None:
    from . import (
        a11y_audit,
        business_canvas,
        clarify,
        code_map,
        dependency_check,
        interface_grounding,
        docstring_audit,
        file_expansion,
        product_fit,
        security_checklist,
        security_steering,
        self_refine,
        task_decomposition,
        readme_check,
        report_gaps,
        research_sources,
        report_grounding,
        metamorphic,
        spec_align,
        suggestions,
        security_audit,
        static_gate,
        test_depth,
        cove,
        verdict_votes,
        design_debate,
        design_review,
        ui_spec,
        api_contract,
        memory,
        ui_rules,
        qa_traceability,
        qa_test_presence,
        design_traceability,
        build_traceability,
        stub_check,
        targeted_verification,
        base_rules,
        ui_rules,
    )

    for module in (
        report_gaps,
        readme_check,
        research_sources,
        clarify,
        qa_traceability,
        qa_test_presence,
        metamorphic,
        spec_align,
        suggestions,
        test_depth,
        report_grounding,
        security_audit,
        static_gate,
        file_expansion,
        self_refine,
        targeted_verification,
        build_traceability,
        business_canvas,
        product_fit,
        docstring_audit,
        a11y_audit,
        task_decomposition,
        dependency_check,
        interface_grounding,
        security_steering,
        security_checklist,
        stub_check,
        code_map,
        base_rules,
        cove,
        verdict_votes,
        design_debate,
        design_traceability,
        design_review,
        ui_spec,
        api_contract,
        memory,
        ui_rules,
        ui_spec,
    ):
        module.register(gates, hooks, post_gates)
