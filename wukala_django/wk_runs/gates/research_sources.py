"""Live sources for the research and product stages.

Ported from the original pipeline: before the research call the
researcher is told which real papers it found (Semantic Scholar, then
OpenAlex), and before research/product the team sees live web results.
Afterwards the research artifact gets the sources block and the market
block appended, exactly as before - including the honest note when
nothing was found.

The search code itself is wk_core.scholar / wk_core.market, moved
unchanged. Both are network calls with timeouts; when the network is off
they return nothing and the run continues on the model's own knowledge.
"""
from __future__ import annotations

from wk_core.market import format_market_ar, format_market_for_prompt, search_web
from wk_core.scholar import format_sources_ar, format_sources_for_prompt, search_literature


def hook(engine, run, stage, messages, ctx):
    if stage in ("research", "product"):
        results, provider = search_web(run.idea)
        ctx["market"] = (results, provider)
        if results:
            messages.append(
                {"role": "user", "content": format_market_for_prompt(results, provider)}
            )
            engine._activity(
                run, f"بحث السوق: {len(results)} نتائج حقيقية عبر {provider}"
            )
        elif provider:
            engine._activity(run, f"بحث السوق: نتائج {provider} مش مرتبطة بالفكرة - اتفلترت")
        else:
            engine._activity(run, "بحث السوق: لا توجد نتائج حية (لا إنترنت أو حجب)")
    if stage == "research":
        sources, provider = search_literature(run.idea)
        ctx["sources"] = (sources, provider)
        if sources:
            messages.append(
                {"role": "user", "content": format_sources_for_prompt(sources, provider)}
            )
            engine._activity(
                run, f"الباحث وجد {len(sources)} مصادر حقيقية عبر {provider}"
            )
        else:
            engine._activity(run, "الباحث: لا توجد مصادر حية - اعتماد على معرفة الموديل")


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "research":
        return output, model
    sources, provider = (ctx or {}).get("sources", ([], ""))
    results, market_provider = (ctx or {}).get("market", ([], ""))
    output += format_sources_ar(sources, provider)
    output += format_market_ar(results, market_provider)
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("research", []).insert(0, hook)
    hooks.setdefault("product", []).insert(0, hook)
    # the sources block is appended to the finished note, after validation -
    # the same order the original engine uses
    post_gates.setdefault("research", []).append(gate)
