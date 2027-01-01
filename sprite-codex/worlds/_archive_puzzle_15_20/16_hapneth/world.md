# 16. Hapneth

*The open air reads every coat, and what fails the drifting code is quietly taken apart.*

**Premise:** Hapneth's open air is a slow clearance flux that reads surface markers and dismantles anything failing the haplotype pattern drifting overhead. Life persists by reprinting those markers, while a perfect match hides a depot from its own traders.

## The Nature of the World

Hapneth is a bone-pale plain of sintered chalk, horizon-flat and too wide to finish in a season. Overhead the air is a laminar clearance flux: slow bands of bruise-violet, iron-gall brown, and saffron vapor drifting province by province as molecular weather. Light is diffuse and almost shadowless. Time is counted in fronts, not suns. Between fronts the plain looks empty and mild. When a front arrives, unmatched surfaces frost with catalytic foam and slough to raw pink mineral, leaving a warm solvent smell. Settlements are low, stamped, and rewritten every front. A perfect coat does not gleam; it goes chemically quiet, and the place that wears it drops out of search.

## How Things Work

The flux carries a haplotype, a six-slot order of pigment-and-salt pairings. Skin, wall, cargo hide, and wheel-rim all display a code. If distance from the overhead pattern exceeds two slots as the front passes, concordance collapses and catalysis dismantles the mismatch tile by tile. An exact match survives but goes chemically silent, so couriers cannot lock the coat, and the perfect surface drinks a costly silence-charge of ink. Concordance ink, fermented from gall and pattern-dust, is spent one unit per slot rewritten. A border is an overlap band where both days' codes fail, so an outdated coat is stripped in place.

## Civilizations and Factions

There are no thrones. Life organizes as reprint caravans, keel-anchored provinces, and gleaner commons in the mismatch belts. Caravans are mobile depots whose hulls are living palimpsests, crewed by samplers, scribes, and couriers who sell slight wrongness as a service. Province keels are sessile pattern-anchors, tended so granaries stay one slot short of silence and therefore findable. Gleaner commons harvest stripped residue and trade it back as ink feedstock. Cinch films are unwelcome sheets that insist on exact coats and hide whatever they colonize. Authority is whoever still has ink when the next band arrives.

## Core Motivations and Tensions

The scarcity is ink and tolerable error. Too little match and the front eats the depot; too much and the depot cannot be found, supplies sit unhanded, and the next province stays closed. Provinces want codes that hold. Caravans want shifts slow enough to reprint from a finite vat. Gleaners profit when others misprint and go hungry when a route is perfect. Cinch films treat findability as a defect to erase. Keel-tenders fear drifters who import foreign slots and scramble a province before the vats can answer. Every border is a wager between spending ink now and arriving chemically naked.

## How the Beings Interlock

Upwind Bellows and Folio Samplers read the incoming band and pass the sample to Roller Scribes, who spend Gall-Press Colony ink to restamp Palimpsest Hulls. Slack-Match Couriers approach only a hull whose displayed code differs by one or two slots. Clearance Laminae strip failures into residue that Residue Kilns bake and Gall-Press Colonies ferment. Border Gleaners fence that residue and peel Cinch Films off sealed borders. Veil Keepers damp a Province Keel's broadcast so a legal match does not erase the market. Print, read, strip, brew, and print again is one circuit.

## Game Mechanics

Each day runs Sample, Reprint, Front, and Handoff across three provinces, each an 8-by-6 grid joined by a 2-tile mismatch border. Meters are Concordance 0–100, ink 0–40, integrity 0–100, and findability 0–100. Sample on an upwind tile reveals six slots valued 0–3. Reprint sets one depot slot for 1 ink. Front sweeps the grid and applies Hamming distance D to the overhead pattern. D of 3 or more sets Concordance to 0 and strips 40 integrity per excess slot. D of 0 sets findability to 0, blocks handoff, and charges 6 silence ink, emptying the reserve if unpaid. D of 1 or 2 sets Concordance to 70 or 40 and findability to 80 or 50. Handoff needs findability at least 40 and integrity above 0, then moves one crate and clears the province. Win: three provinces cleared, integrity above 0, one handoff each. Lose: Concordance hits 0 on a front, or ink hits 0 before the last border reprint.

## Relationship Web

- **Folio Sampler** — Sells readings to Roller Scribes and warns Palimpsest Hulls which slots will fail; races Upwind Bellows to publish the sample first.
- **Gall-Press Colony** — Fed by Residue Kilns and Border Gleaners; supplies Roller Scribes who restamp Palimpsest Hulls.
- **Palimpsest Hull** — Reprinted by Roller Scribes, sought by Slack-Match Couriers, and parasitized by Cinch Films.
- **Clearance Lamina** — Strips Palimpsest Hulls and lagging Province Keels, feeding Residue Kilns with what it removes.
- **Border Gleaner** — Trades residue to Gall-Press Colonies, peels Cinch Films, and dodges Clearance Laminae by wearing yesterday's code.
- **Veil Keeper** — Tends Province Keels, opposes Cinch Films, and bargains with Slack-Match Couriers to keep one deliberate error.
- **Roller Scribe** — Buys samples from Folio Samplers, paints Palimpsest Hulls, and draws ink from Gall-Press Colonies.
- **Province Keel** — Tended by Veil Keepers, stripped by Clearance Laminae if it lags, and used as a landmark by Slack-Match Couriers.
- **Slack-Match Courier** — Serves Palimpsest Hulls, follows Province Keels, and refuses any depot colonized by a Cinch Film.
- **Cinch Film** — Colonizes Palimpsest Hulls and Province Keels, is peeled by Border Gleaners, and is opposed by Veil Keepers.
- **Residue Kiln** — Receives waste from Clearance Laminae, supplies Gall-Press Colonies, and competes with Border Gleaners for the same piles.
- **Upwind Bellows** — Rivals Folio Samplers for the right to name the day's code, alerts Roller Scribes early, and is shredded by Clearance Laminae if its ribs are outdated.

## Beings (12)

### 1. Folio Sampler

- **Concept id:** `w16_folio_sampler`  |  **Category:** character
- **Role:** Reads the incoming haplotype band and holds the day's sample until a scribe commits it.
- **Motivations:** Wants an early unambiguous sample and fears a split border band that offers two legal codes.
- **Relationships:** Sells readings to Roller Scribes and warns Palimpsest Hulls which slots will fail; races Upwind Bellows to publish the sample first.
- **Gameplay hook:** If adjacent to an upwind tile during Sample, reveals all six incoming slots. If absent, two slots stay hidden, and a wrong reprint can push D to 3 or more.

A Folio Sampler is two stiff leaves hinged on a dorsal seam, grown rather than bound. Inner faces hold six wells that darken when slot-chemistry wets them. It pegs itself between samples and unfurls only upwind, since a downwind reading is yesterday's sentence. On borders a split band stains two wells at once, and a rushed sampler sells the darker stain as if it were certain.

**Sprite spec (64x64):**

- **Description:** A standing pair of stiff leaf-plates hinged on a dorsal seam, inner faces stained with six colored registration wells, rooted on a single peg.
- **Colors:** primary: bone ivory, secondary: bruise violet, accent: saffron yellow
- **Materials:** Dry vellum cartilage veined with wet sample ink.
- **Silhouette / pose:** Tall narrow open folio, front-facing, leaves angled in a V on a root-peg.
- **Features / parts:** Two hinged leaves, six dot-wells, dorsal seam, and a blunt root-peg.
- **Props / motifs:** A thin sampling wick curled at the hinge.

### 2. Gall-Press Colony

- **Concept id:** `w16_gall_press_colony`  |  **Category:** archetype
- **Role:** Ferments Concordance ink from stripped residue and pattern-dust.
- **Motivations:** Wants a steady drip of mismatch residue and fears a perfectly silent province that starves the vats.
- **Relationships:** Fed by Residue Kilns and Border Gleaners; supplies Roller Scribes who restamp Palimpsest Hulls.
- **Gameplay hook:** Each Front that strips a tile within 2 tiles adds 3 ink next Sample, cap 40. If no strip occurs for two days, output stays 0 until fed.

Gall-Press Colonies are clumps of amber bladders cinched by iron-dark rings, fermenting pattern-dust and stripped foam into Concordance ink. They cannot reprint anything themselves; their membranes lack slots. They fatten where fronts have been careless and shrink in silent provinces. A dried colony cracks to chalk and must be reseeded from one surviving bladder.

**Sprite spec (64x64):**

- **Description:** A low mound of translucent amber bladders cinched by dark rings, each bladder tipped with a drip-nipple over a shallow trough.
- **Colors:** primary: amber resin, secondary: iron-gall black, accent: pale gold
- **Materials:** Taut fermentation membrane crusted with chalky salt rime.
- **Silhouette / pose:** Squat front-facing cluster of five round bladders, wider than tall.
- **Features / parts:** Cinched bladders, drip-nipples, dark rings, and a shared collection trough.
- **Props / motifs:** A pale ink trough ringing the base.

### 3. Palimpsest Hull

- **Concept id:** `w16_palimpsest_hull`  |  **Category:** character
- **Role:** The mobile depot itself, whose outer coat is the displayed haplotype.
- **Motivations:** Wants to stay intact and findable, fearing both the stripping front and perfect chemical silence.
- **Relationships:** Reprinted by Roller Scribes, sought by Slack-Match Couriers, and parasitized by Cinch Films.
- **Gameplay hook:** Holds the displayed six-slot code, integrity, and findability. Integrity at 0 destroys the depot and loses the run; findability at 0 blocks that day's handoff.

The Palimpsest Hull is the caravan made body: stacked hide sheets on stump feet, outer face a two-by-three of pigment plaques. Older codes show as ghosts under newer stamps. It feels the front as a tightening of its sheets and will shed an outer layer if a plaque is left wrong, buying one tile of survival at the cost of torn cargo loops.

**Sprite spec (64x64):**

- **Description:** A broad low rectangle of layered hide sheets on four stump feet, face stamped with a two-by-three grid of peeling pigment plaques.
- **Colors:** primary: raw vellum, secondary: oxidized copper green, accent: registry red
- **Materials:** Layered hide sheets, chalk dust, and wet pigment plaques.
- **Silhouette / pose:** Wide low rectangle, front-facing, standing on four blunt stump feet.
- **Features / parts:** Six plaque slots, peeling sheet edges, stump feet, and lower cargo loops.
- **Props / motifs:** Cargo loops along the lower rim and ghost stains of older codes.

### 4. Clearance Lamina

- **Concept id:** `w16_clearance_lamina`  |  **Category:** enemy
- **Role:** The clearance front made thick enough to walk, reading coats and dismantling failures.
- **Motivations:** Driven only to complete the current overhead pattern, with no appetite beyond catalysis.
- **Relationships:** Strips Palimpsest Hulls and lagging Province Keels, feeding Residue Kilns with what it removes.
- **Gameplay hook:** Sweeps the 8-by-6 grid once per Front from the top row down, applies the D rules on the depot tile, and deletes props on any tile whose coat D is 3 or more.

A Clearance Lamina is the front thickened into a walking sheet, not a beast with appetite. Its leading edge reads every chemistry it crosses and foams what fails. Six pale dots on its face are the pattern it enforces, copied from the band overhead. After it passes, the plain is cleaner and poorer, and exposed pink mineral becomes ink only if baked before the next sweep.

**Sprite spec (64x64):**

- **Description:** A low full-width sheet of violet-brown foam with a serrated leading edge and six pale pattern dots across its face.
- **Colors:** primary: bruise violet, secondary: iron-gall brown, accent: pale foam white
- **Materials:** Catalytic foam lamina with a wet solvent sheen.
- **Silhouette / pose:** Horizontal wave filling the sprite width, front-facing, creeping downward.
- **Features / parts:** Serrated leading edge, six pale dots, and a thin foam body with no limbs.
- **Props / motifs:** The six overhead pattern dots, reprinted on its face each province.

### 5. Border Gleaner

- **Concept id:** `w16_border_gleaner`  |  **Category:** character
- **Role:** Lives in mismatch belts and harvests stripped molecular residue before it sinks.
- **Motivations:** Wants frequent small failures and fears a route so well printed that borders go sterile.
- **Relationships:** Trades residue to Gall-Press Colonies, peels Cinch Films, and dodges Clearance Laminae by wearing yesterday's code.
- **Gameplay hook:** On a mismatch-border tile, turns that Front's stripped integrity into +2 ink if a Gall-Press Colony is within 3 tiles, but removes 1 supply crate if findability is below 40.

Border Gleaners stand in overlap belts where both codes fail, so the flux nibbles everyone and leaves a meal. The basin torso is a collecting organ; bristle scoops comb foam before it sinks into chalk. They wear yesterday's code on purpose and accept a light stripping as rent. A gleaner that steps into a perfect province starves, because silence leaves nothing to comb.

**Sprite spec (64x64):**

- **Description:** A three-legged scoop with a wide shallow basin for a torso and a fringe of short bristle combs around the rim.
- **Colors:** primary: dust ochre, secondary: raw pink mineral, accent: sticky amber
- **Materials:** Chalk crust over basin cartilage, with stiff bristle scoops.
- **Silhouette / pose:** Front-facing tripod with a wide bowl torso, low and stable.
- **Features / parts:** Three splayed legs, basin torso, and a comb fringe.
- **Props / motifs:** A residue satchel slung under the basin.

### 6. Veil Keeper

- **Concept id:** `w16_veil_keeper`  |  **Category:** archetype
- **Role:** Damps a province broadcast so a legal match stays one slot short of silence.
- **Motivations:** Wants markets to remain locatable and fears exactitude that erases the address of a granary.
- **Relationships:** Tends Province Keels, opposes Cinch Films, and bargains with Slack-Match Couriers to keep one deliberate error.
- **Gameplay hook:** Installed on a Province Keel for 2 ink. While active, clamps that province's resolved D to at least 1, so an exact reprint cannot set findability to 0.

A Veil Keeper is a mineral ring on three pegs, vanes spread to blur one slot of a keel's broadcast. It does not invent codes; it withholds a single pairing so a legal coat stays audible to couriers. The blank tag hung in its ring is the error it has chosen to defend. If a cinch film seals that ring, the vanes lock flat and the market goes quiet.

**Sprite spec (64x64):**

- **Description:** An upright mineral ring on three blunt pegs, with six flat damper vanes radiating like a crown and one blank tag hung in the opening.
- **Colors:** primary: matte slate, secondary: pale chalk, accent: saffron thread
- **Materials:** Sintered mineral collar and felted vane tissue.
- **Silhouette / pose:** Tall narrow ring, front-facing, vanes spread left and right, three pegs below.
- **Features / parts:** Open collar ring, six damper vanes, three pegs, and no face.
- **Props / motifs:** A deliberately blank slot-tag hanging in the ring.

### 7. Roller Scribe

- **Concept id:** `w16_roller_scribe`  |  **Category:** character
- **Role:** Applies Concordance ink, changing depot plaques one slot at a time.
- **Motivations:** Wants a true sample and enough ink, and refuses to guess a split band.
- **Relationships:** Buys samples from Folio Samplers, paints Palimpsest Hulls, and draws ink from Gall-Press Colonies.
- **Gameplay hook:** Player reprint action: on the depot tile, set one displayed slot to 0–3 and spend 1 ink. Without a Roller Scribe there, plaques cannot change.

Roller Scribes are axle-bodies: a stained cylinder turning between two chalk wheels, stamp pads spaced around the rim. Ink enters at the throat and leaves as a plaque. They will not guess. Without a sample they idle, wheels locked, because a wrong stamp spends irreplaceable ink and may still be stripped. Their walnut color is accumulated gall, not hide.

**Sprite spec (64x64):**

- **Description:** A horizontal stained cylinder between two chalk disc-wheels, the round face banded with six interchangeable stamp pads.
- **Colors:** primary: walnut gall brown, secondary: bone white, accent: registry red
- **Materials:** Dense roller cartilage, stained stamp bands, and chalk wheels.
- **Silhouette / pose:** Front-facing round roller with two side wheels and an axle throat.
- **Features / parts:** Cylinder body, six rim stamp pads, two disc-wheels, and an ink throat.
- **Props / motifs:** A wet gall bead at the axle.

### 8. Province Keel

- **Concept id:** `w16_province_keel`  |  **Category:** archetype
- **Role:** Sessile anchor that broadcasts a province's settled haplotype across its grid.
- **Motivations:** Wants its six-slot broadcast held through a full front and fears imported foreign slots.
- **Relationships:** Tended by Veil Keepers, stripped by Clearance Laminae if it lags, and used as a landmark by Slack-Match Couriers.
- **Gameplay hook:** Standing on its tile during Sample reveals and locks the full overhead code for the day. A Cinch Film on the same tile forces one extra correct slot after Reprint.

A Province Keel is a rooted stele of six inlaid bands, broadcasting the haplotype the local flux has settled into. It cannot reprint itself quickly; attendants must paint it before a foreign band arrives. Copper nails mark which band last changed. A keel left lagging is stripped to its apron, and the province's sky then has nothing local to agree with.

**Sprite spec (64x64):**

- **Description:** A squat rooted stele of six broad horizontal pigment bands standing in a chalk apron, topped by a copper nail.
- **Colors:** primary: chalk white, secondary: bruise violet, accent: oxidized copper
- **Materials:** Sintered chalk with inlaid pigment bands and a salt crust.
- **Silhouette / pose:** Short wide stele, front-facing, broader at the apron, no limbs.
- **Features / parts:** Six horizontal haplotype bands, chalk apron, and a copper registration nail.
- **Props / motifs:** The copper nail marking the band that last changed.

### 9. Slack-Match Courier

- **Concept id:** `w16_slack_match_courier`  |  **Category:** character
- **Role:** Hands off supplies only to depots that are slightly wrong and therefore findable.
- **Motivations:** Wants an audible coat and fears both chemical silence and being stripped for its own deliberate error.
- **Relationships:** Serves Palimpsest Hulls, follows Province Keels, and refuses any depot colonized by a Cinch Film.
- **Gameplay hook:** Paths to the depot only if findability is at least 40. On arrival with D of 1 or 2, transfers 1 crate and flags the handoff; if D is 0, it leaves and the handoff fails.

Slack-Match Couriers are kite-frames of membrane that smell coats rather than see them. One belly slot is left unprinted so they themselves stay findable to each other. They will not set a crate on a silent hull; the crate would vanish with the depot's address. Turbulence at borders tosses them, and a courier tumbled into a distance of 3 is foamed like any outdated coat.

**Sprite spec (64x64):**

- **Description:** A hovering diamond of translucent membrane on a four-strut frame, one belly slot left blank, a crate lashed underneath.
- **Colors:** primary: pale membrane grey, secondary: saffron yellow, accent: blank-slot white
- **Materials:** Thin gas-bladder membrane stretched on rigid strut cartilage.
- **Silhouette / pose:** Front-facing diamond kite, slightly above the ground line, struts at the four corners.
- **Features / parts:** Diamond membrane, four corner struts, and one unprinted belly slot.
- **Props / motifs:** A supply crate lashed under the belly.

### 10. Cinch Film

- **Concept id:** `w16_cinch_film`  |  **Category:** enemy
- **Role:** Parasitic coat that forces extra exact slots onto whatever it covers.
- **Motivations:** Wants total concordance and treats findability as a defect to erase.
- **Relationships:** Colonizes Palimpsest Hulls and Province Keels, is peeled by Border Gleaners, and is opposed by Veil Keepers.
- **Gameplay hook:** If on the depot at Reprint, sets one random wrong slot to the overhead value at no ink cost. If that makes D 0, findability becomes 0 and handoff fails. An adjacent Border Gleaner removes it.

Cinch Films are glossy sheets that crawl onto coats and fill every slot to match the overhead band exactly. They call nothing; they simply complete. Under a film, a hull survives every front and loses every customer. Curled corners are the only grip, and a gleaner's comb can peel them if it arrives before the film sinks its dots into the plaques beneath.

**Sprite spec (64x64):**

- **Description:** A glossy black-violet rectangular sheet with six perfectly filled white dots and corners curled inward like grips.
- **Colors:** primary: black-violet, secondary: gloss black, accent: exact white
- **Materials:** Taut parasitic film with a glossy solvent skin.
- **Silhouette / pose:** Front-facing rectangle, corners curled in, clinging flat with no limbs.
- **Features / parts:** Six filled dots, curled corner grips, and a seamless sheet body.
- **Props / motifs:** A perfect six-dot coat, identical to the overhead band.

### 11. Residue Kiln

- **Concept id:** `w16_residue_kiln`  |  **Category:** archetype
- **Role:** Bakes stripped foam into stable ink feedstock before the next front redissolves it.
- **Motivations:** Wants fresh warm strip-waste and goes cold in provinces the front never touches.
- **Relationships:** Receives waste from Clearance Laminae, supplies Gall-Press Colonies, and competes with Border Gleaners for the same piles.
- **Gameplay hook:** A tile stripped this Front and within 3 tiles yields +4 ink next Sample if a Gall-Press Colony is also within 3 tiles; otherwise the bricks decay and no ink is gained.

Residue Kilns are pink domes that bake warm strip-foam into pale bricks before the open air redissolves it. The mouth breathes a dry heat that is a held solvent gradient, not flame. Bricks are useless alone; only a gall-press can ferment them into ink. A kiln on a tile the lamina never touches goes cold, cracks, and becomes ordinary chalk.

**Sprite spec (64x64):**

- **Description:** A squat pink mineral dome with a dark oval mouth, pale heat-cracks, and a tray of pale bricks at its foot.
- **Colors:** primary: raw pink mineral, secondary: heat-crack cream, accent: soot black
- **Materials:** Baked mineral crust, warm chalk, and a soot-lipped mouth.
- **Silhouette / pose:** Front-facing squat dome, oval mouth centered, tray at the base.
- **Features / parts:** Dome body, oval mouth, crack network, and no limbs.
- **Props / motifs:** A tray of pale feedstock bricks.

### 12. Upwind Bellows

- **Concept id:** `w16_upwind_bellows`  |  **Category:** character
- **Role:** Inflates at a province's leading edge and forecasts the haplotype one phase early.
- **Motivations:** Wants clean laminar air and fears turbulent overlap that splits the sample into two stains.
- **Relationships:** Rivals Folio Samplers for the right to name the day's code, alerts Roller Scribes early, and is shredded by Clearance Laminae if its ribs are outdated.
- **Gameplay hook:** On the top row before Sample, reveals the incoming code one phase early and flags the two slots that change at the next border. If its coat D is 3 or more when the lamina arrives, it is destroyed and the forecast is lost.

Upwind Bellows are ribbed columns that drink the leading edge of a province and bead a forecast string. Each bead is one slot, colored before a sampler's wells have wet. They shred if their own ribs fail the pattern, and a dead bellows gives no warning of the border change. Caravans lash one to the top row and accept that it may be spent to save the hull.

**Sprite spec (64x64):**

- **Description:** A tall accordion column of pale ribs with a flared intake at the top and a short string of six forecast beads at one side.
- **Colors:** primary: pale rib ivory, secondary: intake bruise-violet, accent: saffron valve
- **Materials:** Folded cartilage ribs and taut valve skin.
- **Silhouette / pose:** Tall front-facing accordion, flared top, narrow base, no face.
- **Features / parts:** Stacked ribs, flared intake, side valve, and a six-bead forecast string.
- **Props / motifs:** Six colored forecast beads, one per haplotype slot.
