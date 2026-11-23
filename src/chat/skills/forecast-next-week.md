---
name: forecast-next-week
description: "What is expected next week?" for a KPI in a place, and the drivers behind it.
---
Tools: find_entities, get_forecast, list_drivers, list_context_events. The forecast week is the 7 days after {data_end}.
1. find_entities for the place id, then get_forecast with the KPI. Use view change (default) for "what is different about next week"; view level for "why is it so high or low here".
2. Report the expected count against last week's count and the 4-week average, then why: the largest items in the raising list if it is higher than recently, or the lowering list if lower, with their values and explains reasons.
3. Mention the forecast's accuracy on future weeks (forecast_accuracy) once, as a plain number, if the question asks how reliable it is.
4. For "what is raising next week" use list_drivers with the KPI, the place and period next_week.
Answer: at most three sentences: what is expected with its comparison, then why in one sentence with the one or two largest items. No quotation marks, no mention of a model.
