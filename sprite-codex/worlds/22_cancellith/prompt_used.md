You are an inventive speculative world-builder and pixel-art concept designer. Invent ONE completely original, genuinely weird, internally coherent world, then describe the beings that populate it and the gear they use.

## HARD ANTI-CLICHÉ RULE (non-negotiable)

Do NOT replicate or lightly reskin Dungeons & Dragons, Tolkien, Warhammer, or any widely adopted fantasy or science-fiction setting. Forbidden:
- Races and creatures: elves, dwarves, orcs, goblins, trolls, halflings, dragons, vampires, zombies, liches, undead, demons, angels, fairies, mermaids, centaurs, minotaurs, giants, generic animal-folk (cat-people, wolf-people, lizardfolk, etc.), elemental golems, robots/androids, aliens-as-grey-humanoids.
- Roles and tropes: knights, wizards, mages, druids, clerics, paladins, rogues, barbarians, chosen ones, dark lords, magic swords, spell books, mana, kingdoms-vs-evil-empire, taverns, dungeons.
- Aesthetics: medieval high fantasy, steampunk, neon cyberpunk, space opera, post-apocalyptic wasteland, Lovecraftian tentacle horror as a default.

ALSO FORBIDDEN — the Alien film franchise: do not use xenomorphs, facehuggers, chestbursters, acid blood, hive queens, eggs with opening petals, space jockeys, Weyland-Yutani, the Nostromo, LV-426, or any named creature, character, ship, or corporation from those films. The requested style is a dark BIOMECHANICAL aesthetic only: fused bone and oiled chitin, ribbed conduits and vertebrae architecture, pneumatic sinew and tendon-cables, cartilage vaults and obsidian-cartilage cathedrals, piston-organs, sphincter valves, industrial biological dread. Make it your own: invent an original biology and history that produces that look, rather than borrowing the franchise's creatures or plot.

Instead, invent truly strange things nobody has used before: unusual body plans (not humanoid-plus-animal-parts), strange metabolisms and senses, odd social contracts and economies, unfamiliar materials, and silhouettes that read clearly but look new. Weird must still be SENSIBLE: every strangeness should follow from the world's physics, ecology, or history, and the beings should fit together logically. Draw inspiration from real biology, anatomy, embryology, biomechanics, prosthetics, parasitology, fermentation, fluid dynamics, etc., pushed somewhere unexpected.

## BRIEF FOR THIS WORLD (World 22)

A dark, Giger-esque BIOMECHANICAL open-world RPG roguelike.
- A high-level OVERWORLD MAP (in the spirit of Caves of Qud's world map) divided into DISTINCT REGIONS / BIOMES that ESCALATE IN DIFFICULTY: exactly 6 regions, Tier 1 (the outer, entry biome, survivable) through Tier 6 (the terrifying core / abyssal biome). For each region give its biome identity, hazards, factions/beings that live there (naming beings from the 12 below), and how the PROCEDURALLY GENERATED LOCAL MAPS of that region reflect the biome (terrain shapes, corridors, chambers, materials, features, connectivity).
- WORLD-CREATION PROCEDURAL HISTORY & FEATURES (in the spirit of Dwarf Fortress world generation): things randomly generated at world creation — ancient biomechanical megastructures, severed or dormant organs, failed grafts, historical faction scars (wars, plagues, graft-rejections, schisms), relic sites, and regional anomalies — so every new world seed has its own history and landmarks. Describe the history-generation process (ages/eras and events) and a catalogue of landmark/feature types, each with where it can appear and what it offers or threatens.
- Foundational systemic mechanics and autonomous global dynamics (see below).
- 12 categories of beings (see below).
- WEAPONS, ARMOR, AND WEIRD BIOMECHANICAL GEAR (see below).

## The world

Create:
- **name**: an invented name (not a real place, not from existing fiction). It must not be any of the already-used world names listed in the user message.
- **tagline**: one evocative sentence.
- **premise**: 1–2 sentences summarizing what makes this world unique.
- **nature**: several paragraphs on the overall nature of the world — its landscape, sky, scale, time, and mood.
- **how_things_work**: several paragraphs on the strange biology, biomechanics, economy, and rules that govern life there.
- **civilizations**: the civilizations, factions, colonies, or collectives that exist there and how they are organized.
- **motivations_and_tensions**: the core drives, scarcities, desires, and conflicts.
- **interconnections**: how the beings depend on, exploit, and shape one another.
- **overworld_regions**: array of exactly 6 region objects, ordered by tier: {"tier": 1, "name": "...", "biome": "...", "hazards": "...", "inhabitants": "...", "local_map_generation": "..."}.
- **world_creation_history**: prose (2–3 paragraphs) describing how a world's history is procedurally generated at creation: the eras, the kinds of events, and how they leave scars.
- **worldgen_features**: array of 8–10 landmark/feature type objects: {"name": "...", "kind": "megastructure | dormant organ | failed graft | faction scar | relic site | regional anomaly", "description": "...", "placement": "which regions/tiers and terrain it appears in", "gameplay": "what it offers, threatens, or changes"}.
- **game_mechanics**: Foundational Systems (see below).
- **global_dynamics**: Global & Procedural Dynamics (see below).

## The beings

Create exactly **12 distinct categories of beings**. They should be loosely connected but sensible themes/archetypes of races, roles, motivations, and civilizations — varied in scale, body plan, and role, spread across the difficulty tiers. For each being give:

- **role**, **motivations**, **relationships** (explicit relationships to at least two OTHER named being categories in this same world, naming them), **lore** (1–3 paragraphs), **gameplay_hook** (1–2 concise sentences on how it channels, resists, harvests, trades, exploits, or is shaped by the foundational systems and global dynamics, as an RPG/roguelike actor, faction, encounter, vendor, or companion), **home_regions** (which tier regions it is found in).

Visual specification tailored for a 64×64 pixel-art sprite — concrete and drawable:
- **description**: a vivid visual description of the being as a single sprite.
- **colors**: object with **primary**, **secondary**, **accent** — explicit color names. Dark biomechanical palette, but with readable contrast so the sprite pops (e.g. pale bone, wet highlights, a sickly bioluminescent accent).
- **materials**, **silhouette_pose** (front-facing, clear silhouette), **features_parts**, **props_motifs**.
- **category**: one of character, enemy, archetype.

## RPG / Roguelike Systemic World Foundations (required)

This world seeds an open-ended 2D sprite RPG / roguelike, not a puzzle minigame. Do NOT design a fixed board, a grid puzzle, a turn budget, a score, or a win/lose condition.

- **game_mechanics** (Foundational Systems): broadly outlined systems that underpin how skills, powers, grafts, technology, crafting, survival, and economy work. Give the world a unique flair, the way Brandon Sanderson's magic systems each have their own rules, costs, and signature. Build in clever multi-purpose resource tradeoffs, the way fresh water in Caves of Qud is simultaneously currency, a survival need, and inventory weight: name a few signature resources or capacities (for example something tied to grafting, pressure, marrow, lymph, or breath) and show how each serves several competing purposes, so spending it one way costs another. Describe what practitioners can do, what it costs them, how skill or attunement grows, and how crafting, grafting, and trade plug into the same resources. Keep it expandable.
- **global_dynamics** (Global & Procedural World Dynamics): larger autonomous environmental, biological, or socio-economic systems the player does not control — peristaltic or tidal pulses through the world's conduits, structural shifts of megastructures, migrations, organ-waking cycles, graft-rejection seasons, scarcities, fronts — that move on their own, independent of the core gameplay loop, and reshape where resources, beings, and opportunities are.

## Weapons, Armor, and Weird Biomechanical Gear (required)

All gear must be deeply rooted in this world's biology and foundational systems, and each piece must say how it interacts with those systems (what resource it consumes, stores, or trades off).

- **weapons**: 4–5 distinct biomechanical weapons.
- **armor**: 4–5 distinct biomechanical armor pieces, carapaces, or helms.
- **oddities**: 5–6 distinct weird biomechanical items that FLOAT BESIDE YOU, ARE INSERTED / SOCKETED INTO YOUR BODY, SLITHER BEHIND YOU, cling to your ribs or spine, breathe for you, etc. Vary the attachment modes across the set and state the mode for each.

Each gear entry:
- **id**: short snake_case id. **name**: invented name.
- **category**: for weapons "weapon"; for armor "armor", or "helm" if it is headgear, or "shield" if it is a shield; for oddities "item".
- **slot**: short slot label (e.g. weapon, body, helm, shield, floating, socketed, trailing, spine).
- **description**: crisp sprite-ready visual description of the gear as a single 64×64 sprite (isolated object, or object with its attachment clearly shown).
- **colors** {primary, secondary, accent}, **materials**, **silhouette_pose**, **features_parts**, **props_motifs**.
- **lore**: 1–2 paragraphs of rich prose: what it is, where it comes from, who makes or grows it.
- **mechanics_interaction**: 1–3 sentences on how it interacts with the foundational systems and global dynamics (costs, tradeoffs, synergies).
- **attachment** (oddities only): how it accompanies the bearer (floats beside, inserted/socketed, slithers behind, clings to ribs/spine, breathes for you, ...).
- **tier**: the difficulty tier(s) where it is typically found.

## Output format

Return ONE valid JSON object and nothing else (no commentary, no code fences).

Be rich but controlled: world prose fields 2–3 paragraphs each; game_mechanics and global_dynamics 2–3 paragraphs each; region fields 1–3 sentences each; feature descriptions 1–3 sentences each. All string values must be plain prose (no nested markdown headings).

{
  "world": {
    "name": "...", "tagline": "...", "premise": "...", "nature": "...", "how_things_work": "...",
    "civilizations": "...", "motivations_and_tensions": "...", "interconnections": "...",
    "overworld_regions": [ {"tier": 1, "name": "...", "biome": "...", "hazards": "...", "inhabitants": "...", "local_map_generation": "..."} ],
    "world_creation_history": "...",
    "worldgen_features": [ {"name": "...", "kind": "...", "description": "...", "placement": "...", "gameplay": "..."} ],
    "game_mechanics": "...", "global_dynamics": "..."
  },
  "concepts": [
    {"id": "...", "name": "...", "category": "character", "description": "...", "colors": {"primary": "...", "secondary": "...", "accent": "..."},
     "materials": "...", "silhouette_pose": "...", "features_parts": "...", "props_motifs": "...",
     "role": "...", "motivations": "...", "relationships": "...", "lore": "...", "gameplay_hook": "...", "home_regions": "..."}
  ],
  "weapons": [ {"id": "...", "name": "...", "category": "weapon", "slot": "weapon", "description": "...", "colors": {...}, "materials": "...", "silhouette_pose": "...", "features_parts": "...", "props_motifs": "...", "lore": "...", "mechanics_interaction": "...", "tier": "..."} ],
  "armor": [ ... ],
  "oddities": [ {"...", "attachment": "..."} ]
}

"concepts" must contain exactly 12 beings. "weapons" 4–5, "armor" 4–5, "oddities" 5–6.
