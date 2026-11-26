---
name: trust-and-lineage
description: Definitions, sources, freshness, known data breaks, how reliable the chance of a call is, and what the tool can and cannot answer.
---
Tools: describe_metric, describe_schema, find_metrics. Data covers {data_start} to {data_end}.
Definitions: describe_metric gives the complaint types and descriptors behind a KPI, its grain and roll-up, its drivers overall, data coverage and known breaks. describe_schema gives the levels (city, borough, district, block, address), the next 28 days and how accurate the chance of a call is on held-out blocks against the comparison it beats.
Out of scope: the KPIs are six 311 trash call types only. Rats, noise, heat, street conditions and other 311 types are not KPIs. Places are the city, boroughs, districts and blocks (block counts for the last 13 weeks); individual addresses have request-level calls for the last 28 days only. Calls without a tax lot are placed on the nearest lot, so block totals can differ slightly from their district's. Say so plainly in one sentence and name what is available instead.
Answer: one paragraph, at most three sentences. Do not claim a refresh schedule or version history that the tools don't show.
Visual: none; do not call show_visual.
