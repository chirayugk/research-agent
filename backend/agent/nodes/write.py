"""write_brief: strong LLM writes the prose sections; code renders tables and sources."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from agent import prompts
from agent.llm import BudgetExceeded, call_llm, config_problems
from agent.nodes.common import log, node
from agent.render import assemble, unavailable
from agent.state import AgentState


def facts_block(a: dict[str, Any]) -> str:
    lines = [
        f"- {f['label']}: {f['value']} {' '.join(f'[{s}]' for s in f['source_ids'])}"
        for f in a.get("facts") or []
    ]
    return "\n".join(lines) or "(no computed facts available)"


def news_block(state: AgentState, a: dict[str, Any], with_snippet: bool = True) -> str:
    by_url = {s["url"]: s["id"] for s in a.get("sources") or [] if s["kind"] == "news"}
    lines = []
    for n in state.get("news") or []:
        sid = by_url.get(n["url"])
        if not sid:
            continue
        snippet = f" — {n['snippet'][:220]}" if with_snippet and n.get("snippet") else ""
        lines.append(
            f"[{sid}] | {n.get('published') or 'date n/a'} | {n.get('publisher') or ''} | "
            f"{n['title']}{snippet}"
        )
    return "\n".join(lines)


def risks_block(filing: dict[str, Any] | None, max_chars: int = 9000) -> str:
    if not filing:
        return ""
    heads = filing.get("risk_headings") or []
    if len(heads) >= 5:
        return "\n".join(f"- {h}" for h in heads)[:max_chars]
    return (filing.get("sections") or {}).get("risk_factors", "")[:max_chars]


def clean(text: str) -> str:
    text = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", text.strip())
    text = re.sub(r"^#+ .*\n+", "", text)  # drop a heading if the model added one
    return text.strip()


async def _section(name: str, prompt: str | None, why_missing: str, config: RunnableConfig) -> str:
    if prompt is None:
        return unavailable(why_missing)
    try:
        res = await call_llm(
            "strong",
            [SystemMessage(prompts.SYSTEM_WRITER), HumanMessage(prompt)],
            node=f"write_brief.{name}",
            config={**config, "metadata": {**(config.get("metadata") or {}), "section": name}},
        )
        return clean(res.text) or unavailable("model returned empty output")
    except BudgetExceeded as e:
        return unavailable(f"run budget exhausted ({e})")
    except Exception as e:
        log.exception("section %s failed", name)
        problems = config_problems()
        if problems:
            return unavailable(f"language model not configured ({problems[0]})")
        return unavailable(f"writer error ({type(e).__name__})")


def build_prompts(state: AgentState) -> dict[str, tuple[str | None, str]]:
    c = state["company"]
    assert c is not None
    a = state["analysis"]
    filing = state.get("filing")
    fsid = a.get("filing_source") or "S?"
    facts = facts_block(a)
    news = news_block(state, a)
    risks = risks_block(filing)
    business = ((filing or {}).get("sections") or {}).get("business", "")[:4500]
    base = {"name": c["name"], "ticker": c["ticker"], "filing_sid": fsid, "facts": facts}

    return {
        "snapshot": (
            prompts.SNAPSHOT.format(**base, business=business) if business else None,
            "10-K business description could not be retrieved",
        ),
        "developments": (
            prompts.DEVELOPMENTS.format(**base, news=news) if news else None,
            "no news found for the last 90 days",
        ),
        "bull_bear": (
            prompts.BULL_BEAR.format(
                **base, risks=risks or "(unavailable)", news=news_block(state, a, False) or "(none)"
            )
            if (a.get("facts") or risks)
            else None,
            "insufficient source data",
        ),
        "risks": (
            prompts.RISKS.format(**base, risks=risks) if risks else None,
            "10-K risk factors could not be retrieved",
        ),
    }


@node("write_brief")
async def write_brief(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    specs = build_prompts(state)
    names = list(specs)
    texts = await asyncio.gather(*(_section(n, specs[n][0], specs[n][1], config) for n in names))
    sections = dict(zip(names, texts, strict=True))
    company = state["company"]
    assert company is not None
    md = assemble(company, sections, state["analysis"], state.get("errors") or [])
    return {"sections": sections, "brief_md": md}
