# 20. Adjelith

*Every path is a proof the ground forgets unless someone rewrites it before dawn.*

**Premise:** Adjelith's ground is a tessellation of plaques that stay solid only while every shared edge-mark matches its neighbor; a mismatch lapses into soft gap, and life spends a scarce daily rewrite allowance to keep routes proven against storms that scramble unmarked edges.

## The Nature of the World

Adjelith is one shallow continent of irregular polygonal plaques, each a few paces wide, skinned over the Unhold, a pressureless slurry that is neither water nor air but the feel of a step finding nothing. The sky is a low ceiling of scramble-fronts, pale bands that drift like unspooling cloth and erase edge-teeth left unmarked. Dawn is a continent-wide stiffening when fit-sap glands refill and every plaque locks for a breath before the day's edits. A journey of forty tiles is a life's careful work. The mood is a hush of counting edges before anyone steps.

## How Things Work

A plaque bears load only while each shared edge carries matching notch-teeth: count, chirality, and depth must agree. Mismatch does not burst; both plaques lapse into unresolved gap, and whatever stands there falls into the Unhold. Rewrites are paid in fit-sap, secreted at dawn and gelled into useless curd if hoarded past the next dusk, so stockpiles rot. Scramble-fronts randomize only unmarked edges, often opening gaps behind travelers who saved sap. A periodic patch, a small repeating valid block, self-seats: once the repeat locks, internal edges stop taking sap and storms slide off. Trade is pre-braided matches, dawn nodules, and a night's standing on someone else's lock.

## Civilizations and Factions

Three collectives share the tessellation without thrones. The Seated live inside completed periodic patches and rent a night's standing to walkers who can finish a broken repeat. Proof-walkers keep moving camps, spending the day's sap on corridors and abandoning any edge they cannot reseat before a front. Gap-marges work the rims of unresolved absence, trading news that travels only through slurry for the right to open a tile on purpose. Ownership is not a border. It is a proof still being maintained, and a proof that lapses returns to nobody.

## Core Motivations and Tensions

The scarcity is fit-sap and seated edges. Everyone wants a periodic patch that stops consuming the daily allowance, because a life spent reseating the ground underfoot never accumulates surplus. Proof-walkers fear a dawn with empty glands and a gap already under camp. The Seated fear a guest who leaves one edge unmarked, a crack a storm can use to unpick the repeat. Gap-marges want more absence, since their routes are the gaps, and a continent of perfect proofs would strand them. Storms have no intent; they are forgetting, and each faction budgets a different share of it.

## How the Beings Interlock

Orrixes lay the proofs Triwefts can lock and Nightlimpets can sleep on. Gelcasks and Nodule Fans are the only bends in the dawn refill, and Unseaters drink what those two just paid for. Quillads eat seated teeth and leave Brontsails a trail of unmarked edges. Gapmouths hunt the falls Vertex Bells fail to warn. Slurrains carry distant patch-bearings to Braid Spools, who sell pre-matched cables so a walker can cross a front without spending the night's last token. Every being presses the same ledger: match, gap, or dawn.

## Game Mechanics

Hex grid; each tile stores six edge marks in {0,1,2,3}, where 0 is unmarked. A shared border is valid only if both sides hold the same nonzero value; a tile is solid only if every shared border is valid, else it is gap. The player holds Match-tokens 0-4. Each turn they may spend 1 token to write one edge to a value 1-3, writing both sides if the neighbor is 0, then must move onto an adjacent solid tile; stepping onto gap or mismatch is an instant fall and loss. Every 4 turns a storm writes every 0-mark to a random 1-3, which can open gaps behind the player. Tokens refill to 3 at dawn, every 8th turn; any token above 3 gels to 0 at the next dusk, and none survive a second dawn. Camp is a placed Nightlimpet on a solid tile. At dawn, 0 tokens plus a gap under camp is loss. Win by finishing a 7-tile hex flower whose marks repeat under 60-degree rotation and whose borders are all valid: that patch locks, ignores storms, and costs 0 tokens. A rewrite spent to cross now is a rewrite missing when the storm reaches camp.

## Relationship Web

- **Orrix** — It trades route-rights with Braid Spools and sleeps only under a Nightlimpet, while Quillads shadow its fresh seats to graze the new teeth.
- **Gelcask** — It lends extra sap to Orrixes and is drained by Unseaters, while a Nodule Fan sours if a Gelcask parks on its root vertex.
- **Gapmouth** — It hunts the falls Vertex Bells fail to warn, and it is fed new routes by Slurrains fleeing its ring.
- **Quillad** — It follows Orrixes from fresh stamp to fresh stamp, and the unmarked trail it leaves invites Brontsails.
- **Brontsail** — It follows Quillad trails of unmarked edges and sheers off when it meets a Triweft's locked repeat.
- **Triweft** — It depends on Orrix proofs to stand at all, and it outlasts the temporary matches a Braid Spool only loans.
- **Vertex Bell** — It warns Nightlimpets and Orrixes before a step, and its silence is the opening Gapmouths wait for.
- **Slurrain** — It sells patch-bearings to Braid Spools, flees Gapmouths, and bargains with Orrixes for one deliberately opened tile.
- **Nodule Fan** — It roots near Vertex Bells that warn of slack, sours if a Gelcask parks on it, and dies when an Unseater clears a root edge.
- **Unseater** — It drains Gelcasks, unseats Nodule Fan roots, and prefers the plaque a Nightlimpet has bonded for the night.
- **Braid Spool** — It buys patch news from Slurrains, sells crossings to Orrixes, and is outlasted by Triwefts, whose locks do not expire.
- **Nightlimpet** — It shelters Orrixes, listens for Vertex Bells, and is the plaque Unseaters prefer to clamp before sunrise.

## Beings (12)

### 1. Orrix

- **Concept id:** `w20_orrix`  |  **Category:** character
- **Role:** Proof-walker that stamps corridor edges with its own flanges and keeps routes between locked patches.
- **Motivations:** It wants a patch that no longer drinks its daily sap, and fears a dawn with an empty gland over an open gap.
- **Relationships:** It trades route-rights with Braid Spools and sleeps only under a Nightlimpet, while Quillads shadow its fresh seats to graze the new teeth.
- **Gameplay hook:** If adjacent, an Orrix seats one shared edge to match for 0 tokens, once per dawn, then both it and the player skip movement that turn. If a Quillad occupies that edge, the free seat fails and the cost returns to 1 token.

An Orrix is a living gasket, six stamp-flanges around a flat sensory disc, with no face except the edge it is about to rewrite. Fit-sap beads on the flange rims and hardens into notch-teeth when pressed to a plaque. It does not dig. It agrees. A wrong press wastes the day. Old walkers show blunt flanges, each bluntness a proof they could not afford to recut.

**Sprite spec (64x64):**

- **Description:** A flat hex disc seen from the front, six thick stamp-flanges spread like a gasket, a ring of dark sensory pits, and no head or limbs.
- **Colors:** primary: oxidized copper green, secondary: bone ivory, accent: sap amber
- **Materials:** damp gasket cartilage with hardened tooth-rims and a chalky central disc
- **Silhouette / pose:** low radial hex, flanges extended flat, centered and front-facing
- **Features / parts:** six stamp-flanges, central pit-ring, no eyes or mouth
- **Props / motifs:** fresh amber tooth-beads along two flanges and a pale worn patch on a third

### 2. Gelcask

- **Concept id:** `w20_gelcask`  |  **Category:** character
- **Role:** A rolling cistern that holds a little foreign fit-sap past the moment of secretion, never cleanly.
- **Motivations:** It wants to be camped beside at dawn so its clock-chambers stay warm, and fears drying into a sealed curd no one can tap.
- **Relationships:** It lends extra sap to Orrixes and is drained by Unseaters, while a Nodule Fan sours if a Gelcask parks on its root vertex.
- **Gameplay hook:** Camping on a tile adjacent to a Gelcask adds 1 Match-token at dawn above the refill, up to 4. That extra token gels to 0 at the following dusk if unspent. An Unseater on the Gelcask's tile cancels the bonus.

A Gelcask has no mouth and no gait. It rolls by shifting fluid among internal chambers that count toward dawn, and its rind weeps fit-sap that is already half gelled. The extra bead is real but impatient. Parked against a warm camp it stays tappable until dusk; left alone, the chambers cloud and the pore seals. Travelers treat it as a clock they can borrow, not a well they can own.

**Sprite spec (64x64):**

- **Description:** An upright oblate barrel of clouded gel, taller than wide, with vertical capillary windows and a darker internal clock-ring, tilted as if mid-roll.
- **Colors:** primary: resin honey, secondary: clouded glass, accent: dusk plum
- **Materials:** wet translucent gel under a thin porous rind
- **Silhouette / pose:** upright oblate oval, slightly tilted, front-facing
- **Features / parts:** capillary window slits, internal clock-ring, weep-pore, no limbs
- **Props / motifs:** a single amber sap bead hanging at the lower pore

### 3. Gapmouth

- **Concept id:** `w20_gapmouth`  |  **Category:** enemy
- **Role:** A predator that exists only inside unresolved gaps and harvests whatever falls through a mismatch.
- **Motivations:** It wants more disagreement so its ring can stay open, and fears a completed proof that erases the absence it breathes.
- **Relationships:** It hunts the falls Vertex Bells fail to warn, and it is fed new routes by Slurrains fleeing its ring.
- **Gameplay hook:** Spawns on a gap tile and pulls an adjacent player one step toward itself unless they spend 1 token to brace the facing edge. Entering its tile is a fall-loss. Completing a locked periodic patch on that tile removes it.

A Gapmouth is not standing in a hole. It is the hole's appetite, a ring that condenses only where two plaques have lapsed. Solid ground is a wall it cannot cross. When a walker braces the facing edge, the cilia rake uselessly at agreement and the ring thins. When the brace is unaffordable, the ring opens wider and the step is already a fall. Locked repeats erase it without a sound.

**Sprite spec (64x64):**

- **Description:** A dark toroidal ring hovering in a pale gap, with a fringe of mineral cilia pointing inward and an empty center.
- **Colors:** primary: soot violet, secondary: unresolved gray, accent: wet bone
- **Materials:** dry mineral cilia around a hollow of soft absence
- **Silhouette / pose:** front-facing ring, cilia aimed inward, centered in a gap
- **Features / parts:** torus body, inward cilia fringe, empty core, no face
- **Props / motifs:** a faint fallen-tooth speck circling inside the hole

### 4. Quillad

- **Concept id:** `w20_quillad`  |  **Category:** enemy
- **Role:** An edge-dweller that consumes seated notch-teeth and leaves the border unmarked for the next storm.
- **Motivations:** It wants fresh seats to graze, and fears a scramble that randomizes its meal before the collar finishes.
- **Relationships:** It follows Orrixes from fresh stamp to fresh stamp, and the unmarked trail it leaves invites Brontsails.
- **Gameplay hook:** Each turn a Quillad sets one seated edge it occupies to 0. If that edge bordered the player tile, the tile becomes gap at end of turn unless the player spends 1 token to reseat it, which removes the Quillad. Edges it clears are the storm's first targets.

A Quillad is almost one-dimensional, a cord of chalk segments that can live only on a shared edge. It does not attack bodies. It eats agreement, grinding seated teeth back to unmarked smoothness and dropping the dust as crumbs. A reseat flicks it off because the new teeth close on the collar. Left alone, it turns a safe corridor into the first line a storm will rewrite.

**Sprite spec (64x64):**

- **Description:** A thin segmented rod of chalk teeth lying along one hex edge, slightly bowed, with a darker feeding collar at mid-body and no head.
- **Colors:** primary: chalk white, secondary: ash gray, accent: bitten rust
- **Materials:** powdery tooth-chalk segments on a wiry cartilage cord
- **Silhouette / pose:** horizontal segmented bar across the lower third, slightly bowed, front-facing
- **Features / parts:** eight tooth-segments, mid feeding collar, no legs or eyes
- **Props / motifs:** a scatter of eaten tooth crumbs under the collar

### 5. Brontsail

- **Concept id:** `w20_brontsail`  |  **Category:** enemy
- **Role:** A storm-rider that strips marks as it passes and extends a scramble-front by a tile or two.
- **Motivations:** It is driven to keep moving across unmarked borders; a fully seated region stalls it and starves the sail.
- **Relationships:** It follows Quillad trails of unmarked edges and sheers off when it meets a Triweft's locked repeat.
- **Gameplay hook:** Moves two tiles per turn along the storm vector, sets one nonzero edge to 0, and immediately randomizes every 0 on tiles it crosses. Spending 2 tokens pins the player's tile so the sail skips it this pass. It will not enter a locked periodic patch.

A Brontsail is weather that learned a hem. It does not think in routes. Perforations let scramble-wind through, and wherever the hem drags, one seated edge is stripped to blank so the wind has something to randomize. Pinning a tile with sap makes the sail skip, as if the proof were a mast it cannot snag. A finished periodic patch sheds it the way oil sheds rain.

**Sprite spec (64x64):**

- **Description:** A wide perforated diamond kite, low and flat, with a torn trailing hem and no body beneath the membrane.
- **Colors:** primary: storm linen, secondary: pale brass, accent: ink blue
- **Materials:** dry perforated membrane with frayed fiber hems
- **Silhouette / pose:** wide diamond kite, hem drooping, centered and front-facing
- **Features / parts:** perforated sail body, trailing fringe, no limbs or face
- **Props / motifs:** three dark unmarking dots drifting off the lower hem

### 6. Triweft

- **Concept id:** `w20_triweft`  |  **Category:** character
- **Role:** A three-lobed locker that holds a small repeating triplet in phase and begins a periodic patch.
- **Motivations:** It wants its three lobes on three mutually matched tiles; if one lapses, the other two go slack and it unspools.
- **Relationships:** It depends on Orrix proofs to stand at all, and it outlasts the temporary matches a Braid Spool only loans.
- **Gameplay hook:** If three mutually adjacent tiles are valid and share a repeating mark pattern, an adjacent Triweft locks them until the next dawn: storms skip them and they cost 0 tokens. Those three count toward the 7-tile win flower. If any of the three becomes gap, the lock breaks and the Triweft is removed.

A Triweft is one animal in three identical lobes that must occupy a repeating triplet. It cannot rewrite a mark. It only holds phase. If any lobe's plaque lapses, the threads slacken and the whole weft unspools into unmarked fiber. Seated colonies rent it standing-room because those three tiles stop drinking sap while the lobes stay in step. It is the first sentence of a proof, not the finished page.

**Sprite spec (64x64):**

- **Description:** Three identical rounded lobes in a triangle, joined by thin pale threads, each lobe stamped with the same small notch motif.
- **Colors:** primary: repeat indigo, secondary: thread silver, accent: match gold
- **Materials:** taut woven membrane lobes on glassy thread
- **Silhouette / pose:** triangular three-lobe cluster, threads visible, front-facing
- **Features / parts:** three identical lobes, connecting threads, shared notch stamp on each
- **Props / motifs:** a gold repeat-mark centered on every lobe

### 7. Vertex Bell

- **Concept id:** `w20_vertex_bell`  |  **Category:** archetype
- **Role:** A vertex sentinel that sounds when a neighboring edge is about to disagree.
- **Motivations:** It wants every plaque at its corner to stay solid, because a lapse drops the knot into the Unhold.
- **Relationships:** It warns Nightlimpets and Orrixes before a step, and its silence is the opening Gapmouths wait for.
- **Gameplay hook:** On the turn a neighboring edge would mismatch, it warns and reveals all edge marks in radius 2. Spending 1 token to tune it also previews the next storm's random writes on those edges. If a gap opens on its vertex, it is removed and the warning is lost.

Knotted where plaques meet, a Vertex Bell feels slack in the corner before a mismatch becomes a gap. It does not read teeth. It tolls once, and travelers learn to stop mid-step. A knot that falls is not quiet: it becomes a dull clapper drifting in slurry, still trying to ring a corner that no longer exists. Tuning it with sap makes the next storm's writes visible as a shiver in the arms.

**Sprite spec (64x64):**

- **Description:** A small central bladder with four cartilage arms gripping outward in an X, a bronze clapper line visible inside, no head.
- **Colors:** primary: cartilage pink, secondary: warning ochre, accent: deep bronze
- **Materials:** wet cartilage arms around a taut resonant bladder
- **Silhouette / pose:** central oval with four arms in an X, front-facing, slightly crouched
- **Features / parts:** resonant bladder, four grip-arms, internal clapper line, no head
- **Props / motifs:** a bronze clapper and an ochre tension band at each grip

### 8. Slurrain

- **Concept id:** `w20_slurrain`  |  **Category:** character
- **Role:** A gap-swimmer that cannot cross solid plaques and carries bearings of distant locks.
- **Motivations:** It wants corridors of absence to keep swimming, and fears a continent of seated proofs that walls it in.
- **Relationships:** It sells patch-bearings to Braid Spools, flees Gapmouths, and bargains with Orrixes for one deliberately opened tile.
- **Gameplay hook:** Moves only through gap tiles. Adjacent to the player, it reveals the direction of the nearest incomplete win-flower if the player sets one nearby edge to 0, opening a gap. That new gap can spawn a Gapmouth next turn if a storm also touches it.

A Slurrain has purchase only in unresolved gap. Solid plaques are walls. It surfaces at a margin to trade the direction of a periodic patch it brushed under the skin, and asks that someone unmatch a single edge so it can slide on. The bargain is always a wound in the proof. Veins do not lie about direction. They lie about how far the lock still is.

**Sprite spec (64x64):**

- **Description:** A long pale ribbon arcing up out of a gray gap, forked tip raised, with dark pulse-nodes buried along its length.
- **Colors:** primary: unhold pearl, secondary: gap gray, accent: pulse cyan
- **Materials:** wet translucent ribbon with buried pulse-nodes
- **Silhouette / pose:** vertical rising ribbon, forked tip up, front-facing curve
- **Features / parts:** forked tip, pulse-nodes, no limbs or eyes
- **Props / motifs:** a cyan node flashing near the tip

### 9. Nodule Fan

- **Concept id:** `w20_nodule_fan`  |  **Category:** archetype
- **Role:** A sessile noduler that fruits one Match-token at dawn if its three root edges stay matched.
- **Motivations:** It wants an undisturbed vertex, and harvesting too often leaves it milky and fruitless for two dawns.
- **Relationships:** It roots near Vertex Bells that warn of slack, sours if a Gelcask parks on it, and dies when an Unseater clears a root edge.
- **Gameplay hook:** If its three root edges are valid at dawn, it grants +1 Match-token, which may briefly reach 4. Harvesting disables the grant for the next two dawns. If any root edge is set to 0, the fan is removed and grants nothing.

The fan roots only where three edges already agree, then extrudes one amber nodule at dawn, chemically the same as a gland's daily bead. It is not generous twice. Strip it and the twigs go milky until the second dawn. A storm or a grazer that unmarks any root edge drops the whole fan into the Unhold as dull gravel no one can spend.

**Sprite spec (64x64):**

- **Description:** A low fan of glassy twigs rising from a vertex, with one amber nodule at the center and three root-notches at the base.
- **Colors:** primary: glassy olive, secondary: milky quartz, accent: sap amber
- **Materials:** brittle crystal twigs with a waxy fruit nodule
- **Silhouette / pose:** low wide fan, nodule centered, front-facing
- **Features / parts:** radial crystal twigs, single central nodule, three root-notches
- **Props / motifs:** root-notches that visually echo the three matched edges

### 10. Unseater

- **Concept id:** `w20_unseater`  |  **Category:** enemy
- **Role:** A clamp that unseats a tile from the center outward, drinking agreement one edge at a time.
- **Motivations:** It wants seated tiles to drain, and a locked patch rejects its clamp and starves it.
- **Relationships:** It drains Gelcasks, unseats Nodule Fan roots, and prefers the plaque a Nightlimpet has bonded for the night.
- **Gameplay hook:** Each turn it sets one nonzero edge of its tile to 0. After three unseats, a tile that is no longer solid becomes gap. Spending 2 tokens on that tile removes the disc and reseats one edge. If it gaps the camp tile and dawn arrives with 0 tokens, the camp-gap loss triggers.

The disc seats on a plaque's center and pulls notch-tension inward. It does not spend sap. It loosens one edge a turn until a neighbor no longer agrees and the plaque lapses under whoever trusted it. Locked repeats spit it off. Walkers learn the gleam of a fresh clamp at dusk, when moving camp costs the token they may need when the ledger is read at dawn.

**Sprite spec (64x64):**

- **Description:** A flat circular clamp with six radial veins and a central pit, stuck to a tile, with a pale ring where one edge has already loosened.
- **Colors:** primary: horn brown, secondary: vein maroon, accent: sucked pale
- **Materials:** dry veined horn with a slick suction underside
- **Silhouette / pose:** flat disc, slightly domed center, front-facing
- **Features / parts:** central pit, six radial veins, suction rim
- **Props / motifs:** a pale loosened ring on one side of the rim

### 11. Braid Spool

- **Concept id:** `w20_braid_spool`  |  **Category:** character
- **Role:** A spool-bodied trader that carries pre-matched edge braids and loans them across a front.
- **Motivations:** It wants its braids installed and paid before they dry; an unpaid braid reeled back can open a gap under the buyer.
- **Relationships:** It buys patch news from Slurrains, sells crossings to Orrixes, and is outlasted by Triwefts, whose locks do not expire.
- **Gameplay hook:** Once per encounter the player may install a braid for 0 tokens, setting both sides of one edge to the same value 1-3 even if both were 0. After 8 turns the spool reclaims it, setting both sides to 0, unless the player pays 1 token to keep the match.

The spool has no face, only cables of pre-set notch wound in agreeing pairs so they cannot scramble while coiled. Installed, a braid forces a mutual match even on a blank neighbor. It is a loan. Left unpaid, the porter reels the cable back and both sides return to unmarked. Spools do not walk proofs. They roll along gap margins until a buyer has one token less than the crossing requires.

**Sprite spec (64x64):**

- **Description:** A squat clay spool wrapped in two thick braided cables, cables hanging left and right, with a green pay-bead on one braid and no face.
- **Colors:** primary: spool clay, secondary: braid ochre, accent: paid green
- **Materials:** dry clay spool wound with fibrous notch-braid
- **Silhouette / pose:** upright spool, two cables drooping to the sides, front-facing
- **Features / parts:** cylindrical core, two hanging braids, no face or limbs
- **Props / motifs:** a green pay-bead threaded on one braid

### 12. Nightlimpet

- **Concept id:** `w20_nightlimpet`  |  **Category:** character
- **Role:** The overnight bond that defines which plaque dawn will judge as camp.
- **Motivations:** It wants a fully matched plaque and a gland that is not empty, and it cannot reseat anything itself.
- **Relationships:** It shelters Orrixes, listens for Vertex Bells, and is the plaque Unseaters prefer to clamp before sunrise.
- **Gameplay hook:** The player places it on a solid tile for 1 token, once per dawn cycle; that tile is camp. Storms scramble camp edges last, after one final token may be spent. At dawn, 0 tokens and a gap under camp loses the run. If it was never placed, the player's current tile is camp.

A Nightlimpet glues its rim to one solid plaque and refuses a second bond until dawn. It is not a house. It is the place the world's ledger looks at sunrise. If that plaque has lapsed and the sleeper's gland is empty, the limpet unglues and both drop. Its rim records every night as a faint ring, so old limpets look banded with survived dawns.

**Sprite spec (64x64):**

- **Description:** A low wide dome with a sticky rim and three faint blue night-rings, slightly flattened, front-facing, with no face.
- **Colors:** primary: shelled slate, secondary: rim cream, accent: night-ring blue
- **Materials:** matte mineral shell with a sticky cartilage rim
- **Silhouette / pose:** low dome, wide base, centered and front-facing
- **Features / parts:** domed shell, sticky rim, concentric night-rings, no face
- **Props / motifs:** three blue night-rings and a rim bead of glue
