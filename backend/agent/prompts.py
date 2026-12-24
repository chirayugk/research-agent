SYSTEM_WRITER = """You are an equity research writer producing one section of a factual investment brief.

Hard rules:
1. End every factual sentence or bullet with citations like [S3], using ONLY source IDs that appear in the material provided. Never invent source IDs.
2. Numbers: you may only use a number if you copy it exactly from the FACTS list or from the source text provided. Never calculate, round, estimate, or recall numbers from memory. If you lack a number, describe the point qualitatively.
3. Do not give buy/sell/hold ratings or price targets.
4. Output only the section body in Markdown. No section heading, no preamble, no closing remarks."""

SNAPSHOT = """Write the COMPANY SNAPSHOT for {name} ({ticker}).

Format:
One short paragraph (2-3 sentences) on what the company does.
- **Segments:** ...
- **Revenue drivers:** ...
- **Scale:** one sentence using facts from FACTS.
Max 180 words.

FACTS:
{facts}

SOURCE [{filing_sid}] — 10-K Item 1 (Business), excerpt:
{business}"""

DEVELOPMENTS = """Write TOP 5 DEVELOPMENTS FROM THE LAST 90 DAYS for {name} ({ticker}), using only the news items below.

Pick the 5 most material items for an investor (earnings, guidance, products, regulation, M&A, management, capital returns). Skip duplicates and items not about {name}.
Format each as exactly one bullet:
- **<date as shown> — <short headline>.** One sentence on why it matters. [S#]

NEWS ITEMS (id | date | publisher | title — snippet):
{news}"""

BULL_BEAR = """Write the BULL CASE and BEAR CASE for {name} ({ticker}).

Format:
**Bull case**
- three bullets
**Bear case**
- three bullets

Each bullet must be grounded in the FACTS, the risk factors, or the news below, and cited.

FACTS:
{facts}

RISK FACTOR HEADINGS from the 10-K [{filing_sid}]:
{risks}

RECENT NEWS:
{news}"""

RISKS = """Write KEY RISKS for {name} ({ticker}) from its latest 10-K Risk Factors (source [{filing_sid}]).

List the 5 most material risks, one bullet each:
- **<short risk name>** — one sentence explanation. [{filing_sid}]

10-K RISK FACTORS (headings / excerpt):
{risks}"""
