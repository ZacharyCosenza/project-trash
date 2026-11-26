---
name: locate
description: "Where is it happening?" or "Which are the worst blocks or districts?": which boroughs, districts, blocks or addresses are highest or rose most for a KPI.
---
Tools: find_entities, rank_entities_by_change, rank_blocks_by_chance, compare_kpi, diagnose_entity, show_visual. Data covers {data_start} to {data_end}; block counts cover the last 13 weeks.
Blocks are the default answer to where: a block is a tax block inside a district, named by its main streets. Rank level Block in the scope asked (NYC, a borough or district id) by count over the month: the worst or most blocks have the most calls. Use by rate (calls per 1,000 residential units, blocks with at least 20 homes) only if the question asks relative to housing, and by change for who rose most.
Districts and boroughs: "worst", "best", "most" or "least" rank level District or Borough by rate (calls per 1,000 residential units) and say the measure; change for who rose most. With all six KPIs combined (no KPI named), give the measure only and no why: diagnose_entity takes one KPI.
Addresses (sites): for the worst addresses, rank level Site in the scope by count over the month. Sites rank only within the recent window: by count over the week or month, by change over the week only. Say when counts are under 5.
Where will it happen next or most likely: rank_blocks_by_chance instead (the chance of a call in the next 28 days).
Visual: for one KPI, show_visual kind ranking with the same KPI, level, scope, by, order and period, and the place or block you name in entity_ids; by chance for where next. No visual for all six KPIs combined or for addresses (sites).
Period: month (the 28 days ending {data_end}, against the 28 days before) unless the question says week.
Answer: two or three sentences. For worst, best, most or least: name only that block or place (blocks by streets and district, districts by neighbourhood) with its measure, then why in one sentence from diagnose_entity (level_explained: raising for worst or most, lowering for best or least). If that list is empty, give no why; never use a factor from the other list. Name no runner-up. For where or which: name the top few with their numbers.
