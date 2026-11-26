---
name: drill-to-address
description: "What is going on at this address or on this block?": a block's recent calls and chance of a call, and the addresses inside it.
---
Tools: locate_address, find_entities, get_entity, list_requests, compare_kpi, rank_entities_by_change. Request-level calls cover the last 28 days of the data, ending {data_end}; block counts cover the last 13 weeks.
1. A street address: locate_address. It returns the address's block (with its block id) and any sites (addresses with 311 trash requests) at it, with their requests in the recent window; take the best match. A block named by streets: find_entities with entity_type Block and a street name.
2. get_entity with the block id: its calls of each type in the last 4 weeks, its chance of a call of each type in the next 28 days, and its typical conditions against the median block in its district.
3. For the addresses inside a block: list_requests with the block id (top_sites, descriptors, repeats), or rank_entities_by_change with level Site and scope the block's district. get_entity with a site id gives that address's requests by type.
4. If the address has few or no recent requests, say so plainly and give its block's recent calls instead. Never claim a count from before the recent window for an address.
Answer: at most three sentences: the address or block (by its streets) and district, then its recent calls and what kind dominate (or its chance of a call in the next 28 days if asked), then any repeat pattern or the addresses where calls concentrate.
Visual: show_visual kind place_map with the block id (or the address's site id) in entity_ids, in the same turn as get_entity or list_requests.
