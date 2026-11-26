---
name: entity-lookup
description: "Where does this place or block sit?", its building mix, restaurants, vacant land and baskets.
---
Tools: find_entities, get_entity, locate_address. Data covers {data_start} to {data_end}.
Use find_entities for a place (or entity_type Block with a street name for a block), or locate_address for a street address (it gives the block id and site ids). Then get_entity: its chain up to the city and its typical conditions (small-building share, restaurants, vacant or industrial land, litter baskets). For a block these come with the median block in its district; say whether the block is above or below it.
Answer: one paragraph, at most three sentences, names first (blocks by their streets, districts by neighbourhood).
Visual: show_visual kind place_map with the place, block or address (site id) in entity_ids, in the same turn as get_entity.
