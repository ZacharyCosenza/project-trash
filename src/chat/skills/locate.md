---
name: locate
description: "Where is it happening?": which boroughs, districts or addresses (sites) are highest or rose most for a KPI.
---
Tools: find_entities, rank_entities_by_change, compare_kpi, diagnose_entity. Data covers {data_start} to {data_end}.
Pick by: change (who rose most against the window before), rate (who has the most calls per 1,000 residential units), or count. Period: month (the 28 days ending {data_end}, against the 28 days before) unless the question says week. "Worst", "best", "most" or "least" for districts: rank by rate and say the measure.
Addresses (sites): for the worst, most or top addresses in the city, a borough or a district, rank level Site directly in that scope (NYC, the borough or the district id) by count over the month; no need to go through districts. Sites rank only within the recent window of request-level calls: by count over the week or month, by change over the week only. Sites have small counts: say when counts are under 5, and whether calls are concentrated at a few addresses or spread out (addresses_by_request_count).
Drill: for where is it happening, rank Districts in NYC or a borough (scope = borough id), then the addresses inside the top district with level Site and scope = its id.
Answer: two or three sentences. For worst, best, most or least: name only that place (by neighbourhood) with its measure and the peer median, then why in one sentence from diagnose_entity (level_explained, the raising list for worst or most, the lowering list for best or least). For where or which places: name the top few with their numbers.
