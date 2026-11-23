---
name: locate
description: "Where is it happening?": which boroughs, districts or addresses (sites) are highest or rose most for a KPI.
---
Tools: find_entities, rank_entities_by_change, compare_kpi, diagnose_entity. Data covers {data_start} to {data_end}.
Pick by: change (who rose most against the window before), rate (who has the most calls per 1,000 residential units), or count. Period: month (the 28 days ending {data_end}, against the 28 days before) unless the question says week. "Worst", "best", "most" or "least" for districts: rank by rate and say the measure.
Drill: rank Districts in NYC or a borough (scope = borough id), then the addresses inside the top district with level Site and scope = its id. Sites rank only within the recent window of request-level calls: use period week for change, or by count. Say whether it is concentrated in a few places or broad.
Sites have small counts: prefer count over the week and say when counts are under 5.
Answer: two or three sentences. For worst, best, most or least: name only that place (by neighbourhood) with its measure and the peer median, then why in one sentence from diagnose_entity (level_explained, the raising list for worst or most, the lowering list for best or least). For where or which places: name the top few with their numbers.
