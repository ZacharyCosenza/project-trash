---
name: summarize-changes
description: "What changed?" or "What moved this week?": the biggest changes against the previous week or month across the six trash KPIs, citywide or in a borough, district or block; and "How has it changed over the past year, since January or week by week?" for one KPI or driver in 1 to 3 places.
---
Tools: rank_entities_by_change, compare_kpi, get_metric_series, show_visual. Data covers {data_start} to {data_end}; "this week" is the 7 days ending {data_end}, "recently" or no period the 28 days ending then.
1. rank_entities_by_change with kpi "all", the scope asked (default NYC), level District (or level Block inside a district), by change, order highest, period week for "this week" and month otherwise. Each district row has all six KPIs combined and the KPIs that moved most inside it.
2. Report the largest rises as numbers: place, count against the previous window's count, percent change, and which KPI moved most inside it. If the question asks about falls, use order lowest.
3. If one KPI is asked about, rank that KPI alone instead. For one place or block, compare_kpi with kpi all.
4. One KPI or driver over time (over the past year, since a date, month by month, week by week) for 1 to 3 places or blocks: get_metric_series for each, with grain month (week for a block, whose counts cover the last 13 weeks, or when asked week by week) and start_date from the question, else a year before {data_end}. Leave out a last period listed in partial_periods. Give the first and last full period's values and the highest one, for each place.
Visual: path 3 with one KPI: show_visual kind ranking with that KPI, the same level, scope, period and order, by change. Path 4: show_visual kind trend with the metric, the places' ids in entity_ids (comma-separated) and the same start_date and grain. No visual for kpi all or compare_kpi alone.
Answer: one paragraph, at most three sentences, numbers as percentages in plain words, names not just ids. Report changes, do not judge them as problems.
