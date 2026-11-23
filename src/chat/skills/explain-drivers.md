---
name: explain-drivers
description: "Why is it so high here?", "Why did a KPI rise or fall?", "What is raising it?", "Which districts does a driver (moving days, snow, holidays) affect?", "What drives a KPI?", and what happened around a holiday or storm.
---
Tools: find_entities, diagnose_entity, list_drivers, describe_metric, get_metric_series, list_context_events, list_requests. Data covers {data_start} to {data_end}.
Explain only with the list that matches the question: raising for high, worst, most or rising; lowering for low, best, least or falling. Each item has a kind:
- a condition in the period (weather, DSNY holidays, ASP days, moving days, tonnage, permits), which raised or lowered calls;
- a typical condition of the district (size and residential density, building mix, restaurants, vacant or industrial land, litter baskets), which is why its level is higher or lower than elsewhere, never a change;
- the time of year.
Give each named condition its value (and the typical district's value if it helps) and its explains reason in a short clause. If neither list has anything, say the period's conditions were typical.
Pick the path by the question:
1. Why is it so high or low here: diagnose_entity; use only its level against its peers (calls per 1,000 units and the peer median) and level_explained, not the change.
2. Why did it rise or fall: diagnose_entity once (period week or month; for a dated question set end_date to the last day of that week or month). Use only the change and change_explained, not the level. If the matching list is empty or its items are small next to the change (a few percent against a much larger change), say no clear condition explains it rather than crediting them.
3. What is raising, pushing up or driving it up in a place and period: list_drivers (not diagnose_entity) with kpi, entity_id and period (month, week or next_week). Use only its raising list, with the period's dates. Do not check or report whether calls rose against an earlier window, and nothing that lowers calls.
4. Which districts does a driver affect: list_drivers with driver (and kpi if one is named).
5. What drives a KPI in general: describe_metric; use only drivers_overall: the top three to five, each with its typical size, whether more of it means more or fewer calls (effect), and its explains reason. Not the definition, filing guidance or weekday caveats.
Around a holiday or storm: get_metric_series with grain day from a few days before to about 10 days after, list_context_events for the window, then diagnose_entity with period week ending on the last day of that week. Missed collection cannot be filed for suspended days, so say that in one clause when it collapses around a holiday. Which stream was missed: get_metric_series with by_descriptor true.
Answer: two or three sentences. First what is happening, with its measure and comparison; then why, with the conditions' values and reasons. No earlier windows unless the question is about a change, no other places unless asked.
Example: Throgs Neck, Co-op City has the most illegal dumping in the Bronx, 1.64 calls per 1,000 residential units over the last four weeks against a Bronx median of 0.68. This is mostly due to its high share of units in small buildings (0.47 against 0.39 in the typical district), where residents set bags out at the curb themselves, and its vacant or industrial land, which attracts illegal dumping.
