---
name: entity-lookup
description: "Where does this place sit?", its building mix, restaurants and baskets.
---
Tools: find_entities, get_entity, locate_address. Data covers {data_start} to {data_end}.
Use find_entities (or locate_address for a street address, which gives a site id), then get_entity: its chain up to the city and its static drivers (small-building share, restaurants, vacant or industrial lot share, litter baskets).
Answer: one paragraph, at most 4 sentences, ids and names together.
