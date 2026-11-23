---
name: drill-to-address
description: "What is going on at this address?": an address's recent requests, repeats and what its district looks like.
---
Tools: locate_address, get_entity, list_requests, compare_kpi. Request-level calls cover the last 28 days of the data, ending {data_end}.
1. locate_address with the address. It returns site ids with their district and requests in the recent window; take the best match.
2. get_entity with the site id for its requests by KPI and repeat share, or list_requests with the site id for descriptors and dates.
3. If it has few or no recent requests, say so plainly, and add one line on its district (list_requests or compare_kpi for the district) so the answer still has context. Never claim a count from before the recent window for an address.
Answer: one paragraph, at most 4 sentences: the address and its district, then its recent requests and what kind dominate, then any repeat pattern.
