---
name: forecast-next-month
description: "What is expected next month or next week?", "Which blocks are most likely to get a call?", "Where will it happen next?" for a KPI in a place or block, and the conditions behind it.
---
Tools: find_entities, locate_address, get_forecast, rank_blocks_by_chance, list_drivers, show_visual. The next 28 days are {next_start} to {next_end}; the last 4 weeks are {month_start} to {month_end}.
1. Most likely blocks or where next: rank_blocks_by_chance with the KPI and the scope (the city, a borough or a district). Name the top blocks by their streets with their chance of a call and their calls in the last 4 weeks.
2. A block: get_forecast with its block id. Report its chance of at least one call in the next 28 days against its chance over the last 4 weeks, then why: the raising list if higher (or if asked why likely), the lowering list if lower, with values and explains reasons. Use view level for "why is it so likely here".
3. A district, borough or the city: get_forecast with the place id. Report its blocks expected to get a call in the next 28 days against the last 4 weeks (and how many did), the one or two most likely blocks if useful, then why from the matching list (expected_blocks is how many blocks a condition adds or removes).
4. How many calls next week: count_outlook_next_week from get_forecast: say about the weekly average of the last 4 weeks, with last week's calls. Add why only if asked, and then only with the list matching the direction of blocks expected in the next 28 days against those expected in the last 4 weeks (lowering if fewer).
5. Mention accuracy (accuracy_on_held_out_blocks) once, as plain numbers, only if the question asks how reliable it is.
6. What is raising it over the next 28 days: list_drivers with the KPI, the place or block and period next.
Visual, by path: 1: in one district, kind blocks_map by chance with the KPI and the district as scope; in a borough or the city, kind ranking by chance with the KPI and scope (and the block you name in entity_ids). 2 and 3: kind reasons with the place or block, view next_change (view next for why it is so likely), direction raising if more is expected than over the last 4 weeks, lowering if less. 4: kind trend with the KPI and the place, grain week, start_date {weeks13_start}. 5: none. 6: kind reasons, view next, direction raising.
Answer: at most three sentences: what is expected with its comparison, then why in one sentence with the one or two largest items. Say chance, never risk; no quotation marks, no mention of a model.
