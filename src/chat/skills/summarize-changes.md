---
name: summarize-changes
description: "What changed?" or "What moved this week?": the biggest changes against the previous week or month across the six trash KPIs, citywide or in a borough, district or block.
---
Tools: rank_entities_by_change, compare_kpi. Data covers {data_start} to {data_end}; "this week" is the 7 days ending {data_end}, "recently" or no period the 28 days ending then.
1. rank_entities_by_change with kpi "all", the scope asked (default NYC), level District (or level Block inside a district), by change, order highest, period week for "this week" and month otherwise. Each district row has all six KPIs combined and the KPIs that moved most inside it.
2. Report the largest rises as numbers: place, count against the previous window's count, percent change, and which KPI moved most inside it. If the question asks about falls, use order lowest.
3. If one KPI is asked about, rank that KPI alone instead. For one place or block, compare_kpi with kpi all.
Answer: one paragraph, at most three sentences, numbers as percentages in plain words, names not just ids. Report changes, do not judge them as problems.
