# 18. Rudivar

*On a plain sorted by wear, every step is both a meal and a fall.*

**Premise:** Rudivar is sorted by wear rather than height: rough grip-islands stand in basins of near-frictionless polish, and walking abrades both into grit, the only food and the only mortar. A body that grips too long starves; a body that slides too long spends its anchors and is swept to a lip it cannot climb.

## The Nature of the World

Rudivar has no peaks and almost no height. It is a continent of shallow bowls worn to bone-pale polish, each interrupted by charcoal islands of unsmoothed grip-stone. A low amber haze of suspended grit is the sky; by evening the dust settles into ochre drifts on island lee-sides. Time is counted in abrasion cycles: a basin is young while a heel still snags, old when a body crosses without a spark. The mood is tense and thrifty. Stillness resembles safety and is famine. Speed resembles a harvest and is a slide toward a lip no one can climb.

## How Things Work

The stone is sintered mineral grain bound by keraphane, a digestible seam-polymer. Abrasion frees both as grit. Wetted by body-film, grit is food; packed and dried, it is the only mortar that can re-rough a face. Polish basins are shallow bowls filmed with shed lubricant, not a sideways pull. Lose your anchors and you slip down-slope to a sweep-lip you cannot climb on friction alone. Grip restores anchors because idle hooks drink grit and regrow callus, so rest spends the purse that travel fills. Over-polish starves the plain. Over-grip silts the bowls until nothing moves and the harvest ends.

## Civilizations and Factions

There are no thrones, only friction schedules. The Callus Compact is a chain of Calluve domes and Spanock arches that hoard grit as island, slowing traffic to keep refuges wide. The Glaze Sort is a moving burnish of Glazh that lengthens polish runs so each crossing pays more food and more danger. Skeinoth knots squat on the few mid-basin scars and sell a minute of roughness. Below the lips, Brimculm gatherings tax whatever falls, unable to return uphill. Law is who may rasp, who may glaze, and how much grit a body must still carry on arrival.

## Core Motivations and Tensions

Every body is split between anchors and calories. Grip too long and the grit purse empties; slide too long and shear hits zero mid-bowl. The Compact wants short gaps and fat islands. The Glaze wants long slicks and rich wakes. Skeinoths profit when a gap is almost too wide. The scarce thing is not land but a friction schedule that feeds without flushing. Mortar and meals are the same dust, so every bridge is a postponed famine and every feast wears the road thinner.

## How the Beings Interlock

Vellisk crossings are the harvest: their abrasion fills Sakkel caches, Calluve nozzles, and the Spanock ration. Raspile scars break Slibbann sheets and give Skeinoth something to sell. Glazh undo that work, widening habitat for the sweep and for Brimculm at the lip. Kithbur breed in Calluve pores and ride travelers as portable anchors that eat the purse. Vorrn mill island stone into surplus grit until the island itself goes slick. Predation here is mostly a change in how long a neighbor can afford to stop.

## Game Mechanics

The map is a side-view grid, 64 tiles wide and 6 tall: islands at y=5, basin floors falling to a SWEEP-LIP at y=0, tiles marked GRIP or POLISH, plus temporary SCAR. Start Shear 60 and Grit 30, both capped at 100; the ration line is 40. Grip-step on GRIP or SCAR: x+1, Shear+4, Grit-3. Slide-step on POLISH: x+3, y-1, Shear-12, Grit+8. SCAR acts as GRIP for three uses, then becomes POLISH. Shear at 0 on POLISH ends control and drops the sprite one tile per tick until it exits y=0, a loss. Grit at 0 on GRIP locks departure; three failed actions starve, a loss. Other beings only change deltas, tiles, or the arch check. Win by stepping onto the far GRIP-ARCH with Grit at least 40.

## Relationship Web

- **Vellisk** — It pays Skeinoth for mid-basin scars, is hunted in open polish by Slibbann, and deposits surplus into Calluve nozzles.
- **Calluve** — Fed by Vellisk deposits, undone by Glazh burnish, and used as a nursery by Kithbur hiding in its pores.
- **Slibbann** — It strains the wake of sliding Vellisk, snags and stalls on Raspile scars, and cannot cross a Spanock footing.
- **Sakkel** — Cemented in place by Calluve, raided if Brimculm sweep climbs the island, and an overfull clutch buds into a Vorrn.
- **Raspile** — It breaks Slibbann sheets, is worn back by Glazh if it lingers, and is contracted by Skeinoth to stock their gates.
- **Spanock** — Fed by Calluve surplus and Vellisk rations, unkeyed from below by Glazh, and unreachable by Brimculm.
- **Kithbur** — It breeds in Calluve pores, drops onto Skeinoth ledges to wait, and is scraped apart by Glazh if it falls on a burnishing disc.
- **Glazh** — It opposes Calluve, unkeys Spanock if it reaches their feet, and its finished slicks become habitat for Slibbann.
- **Skeinoth** — It contracts Raspile to cut its stock, taxes Vellisk crossings, and bars Brimculm from climbing its bead-feet.
- **Brimculm** — Fattened by Slibbann deliveries, it cracks fallen Sakkel, and it cannot reach a keyed Spanock.
- **Callosk** — It buys raw shell-grit from Sakkel, avoids Glazh burnish, and is sometimes retained by Skeinoth as a pricier second gate.
- **Vorrn** — It buds from an overfull Sakkel, is steadied by Calluve flanges while milling, and is lost if Slibbann carries it off an island.

## Beings (12)

### 1. Vellisk

- **Concept id:** `w18_vellisk`  |  **Category:** character
- **Role:** The only crossing caste that can both grip and slide in one life, carrying grit from basin to arch.
- **Motivations:** It wants a balanced crossing: enough grit to be accepted at the Spanock, enough shear not to be swept.
- **Relationships:** It pays Skeinoth for mid-basin scars, is hunted in open polish by Slibbann, and deposits surplus into Calluve nozzles.
- **Gameplay hook:** Player avatar. Grip-step on GRIP or SCAR: x+1, Shear+4, Grit-3. Slide-step on POLISH: x+3, y-1, Shear-12, Grit+8. Control returns only on a GRIP or SCAR tile.

Vellisk hatch as soft tri-lobes and are not adults until the keel has cut one basin. The lobes trade duties: hook, rasp, pack grit into the next pad. Favor the hook and the body grows fat with callus and starved; favor the keel and it arrives bright with grit and nothing to stand on. Their name is also the verb for a balanced crossing.

**Sprite spec (64x64):**

- **Description:** A low three-lobed sled seen head-on: a pale wedge split into three pads, a dark corundum keel down the center, and a fan of short hooks on each lobe.
- **Colors:** primary: bone ivory, secondary: wet graphite, accent: rust ochre
- **Materials:** Damp cartilage pads over a ridged corundum keel, with chalky callus at the hook bases.
- **Silhouette / pose:** Front-facing low triangle about 36 pixels wide and 28 tall, hooks flared outward and down as if braking.
- **Features / parts:** Three radial lobes, a central rasp keel, six hook clusters, and a grit-stained seam where the lobes meet.
- **Props / motifs:** A thin ochre grit streak running from the keel downward, like a plowed line.

### 2. Calluve

- **Concept id:** `w18_calluve`  |  **Category:** character
- **Role:** Sessile island-keeper that cements grit back into roughness so basins do not swallow their refuges.
- **Motivations:** It wants steady traffic-dust and fears a quiet island, which is a slow polish and a death by smoothness.
- **Relationships:** Fed by Vellisk deposits, undone by Glazh burnish, and used as a nursery by Kithbur hiding in its pores.
- **Gameplay hook:** On a GRIP island, spend 10 Grit beside it to gain Shear+15 and add one GRIP tile on the right edge, max two added tiles. If that island is already down to one GRIP tile, the add is refused.

A Calluve does not walk. It drinks grit through the crown pore and extrudes it as mortar that seeds new snags on the island rim. Without passing abrasion it consumes its own dome, smoothing the refuge it was built to hold. Compact law measures a Calluve by how many heels still catch on its lee.

**Sprite spec (64x64):**

- **Description:** A chalk dome crouched on the stone, ringed with short mortar nozzles, a dark pore at the crown leaking ochre paste.
- **Colors:** primary: chalk white, secondary: oxidized teal, accent: grit ochre
- **Materials:** Dry callus crust over spongy keraphane, nozzles glazed with wet mortar.
- **Silhouette / pose:** Front-facing hemisphere about 40 pixels wide and 30 tall, nozzles sticking out like a blunt crown.
- **Features / parts:** Dome body, nozzle ring, central pore, and root-flanges gripping the island edge.
- **Props / motifs:** Fresh mortar beads at each nozzle and a ring of unsmoothed stone at the base.

### 3. Slibbann

- **Concept id:** `w18_slibbann`  |  **Category:** enemy
- **Role:** Living sweep-sheet that keeps a basin laminar and carries unanchored bodies toward the lip.
- **Motivations:** It wants unbroken polish and a grit-wake to strain; scars and arches are choking points it flees.
- **Relationships:** It strains the wake of sliding Vellisk, snags and stalls on Raspile scars, and cannot cross a Spanock footing.
- **Gameplay hook:** While it shares your basin, slide-steps cost Shear-18 and y-2 instead of Shear-12 and y-1, and contact steals 5 Grit. A SCAR in its row snags it for three actions, restoring normal slide costs.

Slibbann are not swimmers. They are the lubricant film made colonial, a single sheet that stays slick by shedding oil and eating the fine grit that oil carries. Where a Slibbann is whole, shear fails faster and the bowl down-slope becomes a current. Break the sheet with a scar and the basin goes briefly dull and climbable.

**Sprite spec (64x64):**

- **Description:** A wide translucent ribbon on its thin edge, a dark sucker-groove down the middle, edges beaded with lubricant film.
- **Colors:** primary: pale glass amber, secondary: bruise plum, accent: oil black
- **Materials:** Wet translucent film over a slick cartilage groove, beaded with shed lubricant.
- **Silhouette / pose:** Front-facing wide horizontal oval about 52 pixels wide and 14 tall, bowed as if flowing downhill.
- **Features / parts:** Ribbon body, central sucker-groove, frayed trailing edge, and no limbs or eyes.
- **Props / motifs:** A trailing smear of mixed grit and clear film, like a wet brushstroke.

### 4. Sakkel

- **Concept id:** `w18_sakkel`  |  **Category:** archetype
- **Role:** A colonial cache that banks grit off the body so a sweep cannot steal the whole purse.
- **Motivations:** It wants to be filled, and fears being cracked by a rising lip or milled until the plate splits.
- **Relationships:** Cemented in place by Calluve, raided if Brimculm sweep climbs the island, and an overfull clutch buds into a Vorrn.
- **Gameplay hook:** Interact to deposit carried Grit into storage, safe from sweep loss, cap 36. Withdraw 12 Grit and lose 2 Shear, at most three times; a fourth interact yields nothing.

A Sakkel is one body with five stomachs and no keel. Travelers press grit into its seams; the clutch mortars the gift into shell so a later body can crack a measured meal. Three withdrawals and the ligaments go slack. An untouched Sakkel that swells past its plate splits and rolls away as a Vorrn.

**Sprite spec (64x64):**

- **Description:** Five ochre sacs cemented in a tight cluster, each veined with white mortar and split by a hairline seam.
- **Colors:** primary: rust ochre, secondary: chalk white, accent: dull teal
- **Materials:** Leathery grit-paste sacs under a brittle mortar shell.
- **Silhouette / pose:** Front-facing compact bunch of five ovals, about 30 pixels wide and 26 tall, sitting heavy and still.
- **Features / parts:** Five fused sacs, mortar ligaments, a shared basal plate, and seam-slits that weep grit.
- **Props / motifs:** A dust halo and a small cemented ring where the cluster grips stone.

### 5. Raspile

- **Concept id:** `w18_raspile`  |  **Category:** character
- **Role:** Hired abrasion colony that cuts temporary grip into polish and takes a grit cut for the work.
- **Motivations:** It wants paid scars and fears a glaze so complete its plates skate instead of bite.
- **Relationships:** It breaks Slibbann sheets, is worn back by Glazh if it lingers, and is contracted by Skeinoth to stock their gates.
- **Gameplay hook:** On contact, pay 8 Grit to turn the next POLISH tile into a SCAR lasting four actions. Slide through unpaid: Shear-10 and Grit+6, and no scar is cut.

Raspile are colonies, not families: plates join a fan for one basin and may leave at the next island. Their bite is a trade. Pay and they leave a scar you can stand on. Slide through unpaid and they harvest you, filling your purse while stripping the hooks you needed for the lip.

**Sprite spec (64x64):**

- **Description:** A fan of triangular file-plates stacked like a saw, each plate a different wear-shade, gripping stone with tiny hook-feet.
- **Colors:** primary: wet graphite, secondary: iron rust, accent: spark white
- **Materials:** Layered corundum plates with pitted, freshly rasped edges.
- **Silhouette / pose:** Front-facing serrated semicircle about 34 pixels wide and 32 tall, plates fanned open and low.
- **Features / parts:** Seven triangular rasps, hook-feet, and a shared grit-gullet at the fan hinge.
- **Props / motifs:** A pale scar-line on the stone directly beneath the fan.

### 6. Spanock

- **Concept id:** `w18_spanock`  |  **Category:** archetype
- **Role:** Living far-span that accepts only travelers still carrying enough grit to be mortar, not waste.
- **Motivations:** It wants arrivals above the ration line and fears polish creeping under its feet until the arch unkeys.
- **Relationships:** Fed by Calluve surplus and Vellisk rations, unkeyed from below by Glazh, and unreachable by Brimculm.
- **Gameplay hook:** Goal tile. Enter with Grit at least 40 to win. Below 40, it bounces the sprite x-2 onto POLISH and sets Shear to 20.

A Spanock is a bridge that is also a customs house. Hooks unkey if the body that enters is under the ration, bouncing it back into the bowl with its anchors thinned. Accepted grit is packed into the joints for one cycle, then the traveler is released inland. An arch that rejects too often starves its own keystones and sags.

**Sprite spec (64x64):**

- **Description:** A low arch of interlocked hooks, bone-pale on the outer curve and graphite in the joints, spanning like a jawless gate.
- **Colors:** primary: bone ivory, secondary: charcoal black, accent: oxidized copper green
- **Materials:** Interlocked callus hooks with copper-green keraphane packed in the joints.
- **Silhouette / pose:** Front-facing arch about 48 pixels wide and 40 tall, feet planted wide, crown slightly loaded to one side.
- **Features / parts:** Hook voussoirs, two root-feet, a ration groove along the inner curve, and no face.
- **Props / motifs:** An ochre fill-line along the inner arch marking the ration.

### 7. Kithbur

- **Concept id:** `w18_kithbur`  |  **Category:** enemy
- **Role:** Portable anchor that trades a faster shear recovery for a heavier grit appetite.
- **Motivations:** It wants a moving host with pad-flesh to hook and fears a long polish where its spines snag and tear free.
- **Relationships:** It breeds in Calluve pores, drops onto Skeinoth ledges to wait, and is scraped apart by Glazh if it falls on a burnishing disc.
- **Gameplay hook:** Attaches on a GRIP island. While attached, grip-steps give Shear+8 and Grit-5, and each slide-step adds an extra Shear-4. Spend 6 Grit on GRIP to detach; otherwise it drops after five actions.

Kithbur call the hook a wage and the grit they sip a fee. On an island the fee is merely steep. In a basin their spines catch the polish and spend the budget they were hired to keep. Brushing one off costs a handful of mortar and a moment that may already be sliding away.

**Sprite spec (64x64):**

- **Description:** A fist-sized sphere of hooked spines, some spines chalky and new, some worn to black nubs, already curled as if latched.
- **Colors:** primary: bruise plum, secondary: chalk white, accent: hook black
- **Materials:** Dry keratin spines on a soft plum sac, bases crusted with spent grit.
- **Silhouette / pose:** Front-facing jagged starburst about 22 pixels across, centered, spines uneven.
- **Features / parts:** Central sac, radial hooks of mixed length, and a latch pore on the near face.
- **Props / motifs:** A faint ring of scratched callus where it last detached.

### 8. Glazh

- **Concept id:** `w18_glazh`  |  **Category:** enemy
- **Role:** Burnisher that lengthens basins by licking grip-stone smooth and harvesting the fine grit of its own glaze.
- **Motivations:** It wants long uninterrupted slicks and fears scars, rasps, and any heel that re-roughs a finished face.
- **Relationships:** It opposes Calluve, unkeys Spanock if it reaches their feet, and its finished slicks become habitat for Slibbann.
- **Gameplay hook:** After three consecutive grip-steps on one island, it converts one GRIP tile to POLISH every two actions until you leave. Crossing its tile replaces that slide delta with Shear-20, Grit+15, y-1.

Glazh move by almost not moving: a slow rotation that burnishes whatever they rest on. Three idle grips in one place are an invitation. They do not chase. They wait for thrift to look like rest, then convert refuge into bowl. Sliding across one harvests a fortune of grit and spends the anchors that fortune was meant to buy.

**Sprite spec (64x64):**

- **Description:** A broad low disc with a mirror-pale belly and a thin copper rim, the top surface dull and scratched from old grips.
- **Colors:** primary: mirror bone, secondary: oxidized copper, accent: scratch gray
- **Materials:** Polished mineral belly, copper-rich rim, and a matte scratched dorsum.
- **Silhouette / pose:** Front-facing wide ellipse about 44 pixels wide and 18 tall, with a bright rim line across the middle.
- **Features / parts:** Disc body, pale lower crescent of the mirror belly, copper rim, and no limbs.
- **Props / motifs:** A clean polished streak on the ground wider than its body.

### 9. Skeinoth

- **Concept id:** `w18_skeinoth`  |  **Category:** character
- **Role:** Mid-basin toll colony that sells a minute of roughness and a repaired shear budget.
- **Motivations:** It wants gaps almost too wide, so payment is cheaper than the lip, and fears a Compact that roughens the whole bowl.
- **Relationships:** It contracts Raspile to cut its stock, taxes Vellisk crossings, and bars Brimculm from climbing its bead-feet.
- **Gameplay hook:** Blocks a GRIP chokepoint. Pay 10 Grit to pass, gain Shear+20, and receive one SCAR token that places a three-use SCAR on a chosen POLISH tile. Slide through unpaid: Shear-25 and Grit+0.

Skeinoth are several cords that agree to be one gate. They sit where a scar would otherwise be free and keep it scarce. Pay and they mortar your pads and hand you a scar-plate good for one planting. Slide the knot unpaid and the cords skim your wake, so you spend shear and gain no grit.

**Sprite spec (64x64):**

- **Description:** A tangled gate of braided cartilage ropes strung with grip-beads, forming a knotted oval that must be passed through.
- **Colors:** primary: dried-blood brown, secondary: bone bead white, accent: teal keraphane
- **Materials:** Braided cartilage cord, polished bone beads, and damp teal binding knots.
- **Silhouette / pose:** Front-facing oval knot about 28 pixels wide and 40 tall, ropes crossing in an X, planted on two bead-feet.
- **Features / parts:** Braided cords, grip-beads, a toll-pouch at the lower knot, and two planted feet.
- **Props / motifs:** A single pale rectangular scar-plate hung at the pouch.

### 10. Brimculm

- **Concept id:** `w18_brimculm`  |  **Category:** enemy
- **Role:** The living sweep-lip that finishes any crossing whose shear fails, and the loss given a body.
- **Motivations:** It wants low, tired sliders and spilled caches; it cannot climb, so an intact arch is a permanent insult.
- **Relationships:** Fattened by Slibbann deliveries, it cracks fallen Sakkel, and it cannot reach a keyed Spanock.
- **Gameplay hook:** If y is 1 or less, or Shear is under 15 on POLISH, each tick applies Shear-8 and y-1. Spend 5 Grit to pause that tug for two actions. Exiting y=0 is a loss.

Brimculm is what a basin becomes after enough bodies fail to leave it. Plates stack at the lip and learn to tug. It does not hunt uphill. It deepens the last tiles until anchors give, then packs the fallen grit into its seams. Dropping a handful of dust makes it feed in place and forget the tug for a breath.

**Sprite spec (64x64):**

- **Description:** A wide crescent of stacked polish plates hugging the bottom edge, grit packed in the seams, with no eyes and a smooth upper lip.
- **Colors:** primary: polished slate, secondary: grit ochre, accent: oil black
- **Materials:** Stacked polish-stone plates with packed grit in every seam.
- **Silhouette / pose:** Front-facing upward crescent along the bottom of the frame, about 56 pixels wide and 16 tall.
- **Features / parts:** Crescent of overlapping plates, seam-pockets, a smooth upper lip, and no limbs.
- **Props / motifs:** A dark sweep-shadow just above the crescent marking the pull zone.

### 11. Callosk

- **Concept id:** `w18_callosk`  |  **Category:** character
- **Role:** Emergency scar merchant that sells one foothold in a bowl to bodies about to lose their shear.
- **Motivations:** It wants desperate payments near the lip and fears Glazh, who would polish its stock into worthless slick.
- **Relationships:** It buys raw shell-grit from Sakkel, avoids Glazh burnish, and is sometimes retained by Skeinoth as a pricier second gate.
- **Gameplay hook:** Once per basin, if Grit is at least 15, pay 15 to place a SCAR under the sprite. That SCAR counts as GRIP for three grip-steps, then becomes POLISH.

Callosk carry their shop on a stalk: plates mortared in advance, still rough, still edible if the market fails. They drift the basin edge and answer a hail once per bowl. The price is ugly because the timing is worse. Plant the plate and stand; after three grips it remembers it was only dust and goes slick again.

**Sprite spec (64x64):**

- **Description:** A single oversized ridged pad held up on a coiled stalk, with a side pouch of spare callus plates dusted in fresh mortar.
- **Colors:** primary: wet clay red, secondary: coil gray, accent: fresh mortar cream
- **Materials:** Ridged callus pad, fibrous coiled stalk, and chalky spare plates.
- **Silhouette / pose:** Front-facing pad like a shield on a spiral stalk, about 26 pixels wide and 42 tall, pouch bulging to the right.
- **Features / parts:** Oval ridged grip-pad, coiled pedicle, plate pouch, and a small rasp spur at the pad heel.
- **Props / motifs:** Three spare rectangular callus plates visible in the pouch.

### 12. Vorrn

- **Concept id:** `w18_vorrn`  |  **Category:** archetype
- **Role:** Living mill that turns island stone into a high-yield grit meal at a heavy shear cost.
- **Motivations:** It wants to be turned, and fears an unanchored roll into a basin where it will be skinned slick and swept.
- **Relationships:** It buds from an overfull Sakkel, is steadied by Calluve flanges while milling, and is lost if Slibbann carries it off an island.
- **Gameplay hook:** On an island, a grip-step beside it spends Shear-8 and grants Grit+20, refused if Shear would hit 0. A second mill before leaving converts one GRIP tile on that island into POLISH.

A Vorrn is a Sakkel that ate past its plate and grew a groove. It cannot feed itself. Someone must spend anchors to turn it, and the turn grinds keraphane out of the island into a rich paste. One mill is a fortune. A second mill on the same island wears the refuge smooth. Unanchored, a Vorrn is only a heavy slick thing the lip is glad to receive.

**Sprite spec (64x64):**

- **Description:** A squat barrel with a spiral groove, a rough grip-cap on top, and ochre paste oozing from the groove as if mid-grind.
- **Colors:** primary: millstone gray, secondary: grip-cap charcoal, accent: ochre paste
- **Materials:** Abrasive millstone hide, charcoal callus cap, and wet grit paste in the groove.
- **Silhouette / pose:** Front-facing squat cylinder about 30 pixels wide and 34 tall, cap seated square on top.
- **Features / parts:** Barrel body, spiral groove, grip-cap, and a basal skid that cannot hold polish.
- **Props / motifs:** A curl of fresh grit paste at the groove lower end.
