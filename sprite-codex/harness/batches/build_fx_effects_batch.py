# -*- coding: utf-8 -*-
"""FX8: build the effect-still art batch JSON (sprite_batch_fx_effects.json).

One entry per still that the 8 ranged seed effects and the 4 demo effects
need, id = the art id used in the seed spec. Same intake format as
sprite_batch_terrain_objects.json (root world + batch + concepts).

The world block is read (read-only) from the terrain batch file so it stays
byte-identical to the shipped Cancellith world. Usage:

  python build_fx_effects_batch.py <path-to-sprite_batch_terrain_objects.json>

Writes sprite_batch_fx_effects.json next to this script. The batch file
should then be copied to C:\\Users\\edwar\\development\\cancellith-design.
"""
from __future__ import annotations

import json
from pathlib import Path

WORLD_ID = "22_cancellith"
WORLD_NAME = "Cancellith"
BATCH_GROUP = "fx_effects"
ASSET_KIND = "effect_still"
RENDER_MODE = "transparent_cutout"
SIZE = [64, 64]

# Prompt tail shared by every entry: one centered still, flat clean
# background, pixel art, no text.
TAIL = ("single centered object, whole sprite fully visible and not cropped, "
        "flat clean solid background, no text, no letters, no numbers, no "
        "watermark, crisp 16-bit pixel art.")

# art id -> (name, description, colors, materials, silhouette_pose,
#            features_parts, props_motifs, prompt body, game_ref)
ENTRIES = [
    (
        "fx.align_strike.shaving",
        "Align strike shaving",
        "A thin curling sliver shaved from a living aligned-bone forearm cup, "
        "ivory-pale like a wood shaving, fine trabecular grain streaking "
        "along its length, sharp feathered edge, caught mid-flight and "
        "spinning. Weird organic projectile, not a knife.",
        {"primary": "#e8d9a0", "secondary": "#8a7a4a", "accent": "#f2e8c0"},
        "aligned bone",
        "thin curling sliver in flight",
        "trabecular grain streaks",
        "none",
        "A thin curling shaving of pale ivory aligned bone, like a wood "
        "shaving cut from living lattice bone, fine dark trabecular grain "
        "streaking along its curl, sharp feathered torn edge, slight "
        "marrow-oil sheen, flying flat and spinning, anatomical and "
        "unsettling, no blade, no metal.",
        "fx.seed power.align_strike layer shaving",
    ),
    (
        "fx.align_strike.decal",
        "Align strike unknit decal",
        "A flat irregular decal where bone grain has unknitted into pale "
        "flakes: a rough splinter-shaped patch of loosened pale shards and "
        "powder with grain lines pulling apart.",
        {"primary": "#cfd6b8", "secondary": "#e8d9a0", "accent": "#8a7a4a"},
        "unknitted bone grain",
        "flat ground decal patch",
        "pulling-apart grain lines",
        "loose pale flakes",
        "A flat irregular impact decal on bone ground where the grain has "
        "unknitted: a rough splinter-shaped patch of loosened pale flakes "
        "and bone powder, fine grain lines pulling apart at the edges, dull "
        "sage-ivory tones, seen as a top-down ground mark, no blood, no "
        "cracks in stone.",
        "fx.seed power.align_strike layer unknit.decal_art",
    ),
    (
        "fx.align_strike.flakes",
        "Align strike bone flakes",
        "A small scatter of pale bone flakes and powder drifting apart, "
        "thin brittle plates chipped from aligned bone, matte ivory with "
        "dustier edges.",
        {"primary": "#e8e4c8", "secondary": "#8a7a4a", "accent": "#cfd6b8"},
        "bone",
        "loose scatter of small flakes",
        "powdery dust",
        "none",
        "A loose scatter of small pale bone flakes and fine powder drifting "
        "apart, thin brittle plates chipped from aligned lattice bone, matte "
        "ivory with dusty crumbling edges, a few fragments larger than the "
        "rest, quiet and dry, no fire, no sparks.",
        "fx.seed power.align_strike layer flakes.art",
    ),
    (
        "fx.w22_cupflinger.disc",
        "Cupflinger disc",
        "A small wet-slate cupped disc pared from lyse-disc stock, dark "
        "slate-grey body with a bright enzyme-yellow rim, cupped like a tiny "
        "paleon, driven by a piston bulge, spinning flat.",
        {"primary": "#d9c84a", "secondary": "#8a7420", "accent": "#f4e878"},
        "pared lyse-disc stock",
        "small cupped disc, edge on",
        "enzyme-yellow rim",
        "piston bulge notch",
        "A small cupped disc pared from dark wet-slate bone stock, glossy "
        "slate-grey body with a bright enzyme-yellow wax rim, shallow cup "
        "shape like a tiny paleon tool, one small piston-bulge notch on the "
        "back, wet mineral sheen, mechanical but organic, no metal, no gear "
        "teeth.",
        "fx.seed weapon.w22_cupflinger layer disc.sprite_art",
    ),
    (
        "fx.w22_cupflinger.rim_stamp",
        "Cupflinger rim stamp",
        "A small trail stamp: a broken crescent arc of enzyme-yellow rim "
        "shine with faint slate dust, the ghost of the disc's rim passing "
        "through the air.",
        {"primary": "#f4e878", "secondary": "#8a7420", "accent": "#d9c84a"},
        "rim shine and slate dust",
        "broken crescent arc",
        "fading tail dust",
        "none",
        "A short broken crescent arc of glowing enzyme-yellow rim shine with "
        "a faint trail of dark slate dust behind it, the ghost of a spinning "
        "disc edge passing through air, tapering at both ends, soft glow "
        "edges, abstract motion mark, no weapon visible.",
        "fx.seed weapon.w22_cupflinger layer rim.sprite_art",
    ),
    (
        "fx.lease_lock.ring_stamp",
        "Cinchlease ring stamp",
        "A small clasp-ring of grown trabeculae, ivory-tan lattice bone "
        "segments interlocked like a biological chain collar, tiny clasp "
        "hooks folded inward, mid-reach through the air.",
        {"primary": "#d8cbb0", "secondary": "#c9b890", "accent": "#e8dcc0"},
        "grown trabecular bone",
        "small open ring of lattice segments",
        "inward clasp hooks",
        "none",
        "A small ring grown from ivory-tan trabecular lattice bone, "
        "interlocking segments like a biological chain collar, tiny blunt "
        "clasp hooks folded inward on one side, porous bone texture, warm "
        "matte finish, anatomical jewelry, no metal links, no runes.",
        "fx.seed power.lease_lock layer ring.sprite_art",
    ),
    (
        "fx.lease_lock.seat",
        "Cinchlease seat decal",
        "A residue decal of a cinched seat: a ring of small bone clasps "
        "and suction pads pressed flat into the surface, tan-ivory, with a "
        "compressed dust halo where the seat bit down.",
        {"primary": "#d8cbb0", "secondary": "#c9b890", "accent": "#e8dcc0"},
        "bone clasps on compressed dust",
        "flat ring decal",
        "suction pad impressions",
        "compressed dust halo",
        "A flat circular ground decal of a locked seat: a ring of small "
        "blunt bone clasps and soft suction pads pressed into a compressed "
        "dust halo on pale bone ground, tan-ivory tones, faint radial "
        "stress marks, top-down view, industrial and bodily at once, no "
        "metal manacles.",
        "fx.seed power.lease_lock layer seat.art",
    ),
    (
        "fx.lease_lock.rent_token",
        "Rent token",
        "A single amber tallow-drop rent token, a heavy bead of marrow-oil "
        "fat hung from a tiny clasp hook, warm translucent amber with a "
        "dark sediment speck suspended inside.",
        {"primary": "#e0b040", "secondary": "#8a6420", "accent": "#f4d878"},
        "marrow-tallow fat",
        "single hanging droplet",
        "tiny clasp hook at the top",
        "suspended sediment speck",
        "A single heavy droplet of amber marrow-tallow fat hanging from a "
        "tiny ivory clasp hook, warm translucent oil with a dark sediment "
        "speck suspended inside, glossy wet highlight, thick viscous bottom "
        "edge about to stretch, small and precious, no coin, no gemstone.",
        "fx.seed power.lease_lock layer rent.art",
    ),
    (
        "fx.breath_draw.stick",
        "Stickclap residue",
        "A residue decal of a stuck valve: a small blue-grey valve-cusp, "
        "fleshy and ribbed like the inside of a lung, frozen half-open and "
        "stiff, pressed flat onto the surface with a faint vapor wisp.",
        {"primary": "#9ab8bc", "secondary": "#5a7a80", "accent": "#dceef0"},
        "valve tissue",
        "small half-open valve cusp",
        "ribbed fleshy folds",
        "faint vapor wisp",
        "A small stiff valve cusp of blue-grey ribbed tissue, fleshy and "
        "lung-like, frozen half-open in a stuck posture, pressed flat onto "
        "a surface with one faint pale vapor wisp curling off it, cold damp "
        "sheen, anatomical and quiet, no machinery screws, no smoke fire.",
        "fx.seed power.breath_draw layer stick.art",
    ),
    (
        "fx.breath_pledge.lumen",
        "Spokevow lumen",
        "A residue decal of a sealed lumen: a ring of pale violet rib-flesh "
        "closed around a bright inner opening, like a vow-seal cut in "
        "cartilage, softly glowing from within.",
        {"primary": "#c8b0d8", "secondary": "#b090c8", "accent": "#d8c0e8"},
        "rib cartilage",
        "flat ring decal with sealed center",
        "radial rib fibers",
        "inner glow",
        "A flat circular decal of a vow seal cut into pale violet rib "
        "cartilage: a ring of smooth fibrous tissue closed around a small "
        "bright inner opening that glows softly, radial fiber lines, "
        "faint lavender light leaking through the seam, anatomical sigil, "
        "no written characters, no magic circle geometry.",
        "fx.seed power.breath_pledge layer lumen.art",
    ),
    (
        "fx.debt_invoice.ledger_ring",
        "Ledger ring",
        "A copper ledger ring written in marrow-tallow ink, a torus of "
        "congealed copper-orange fat with a darker inked seam running "
        "through it, flying through the air trailing faint ink droplets.",
        {"primary": "#c88a50", "secondary": "#6a4020", "accent": "#e0a868"},
        "congealed tallow ink",
        "small flying ring",
        "inked seam through the ring",
        "trailing ink droplets",
        "A small flying ring of congealed copper-orange marrow-tallow ink, "
        "glossy fat torus with a darker inked seam running around through "
        "it, two tiny ink droplets flaking off the trailing edge, warm "
        "waxy sheen, accounting made flesh, no paper, no coins.",
        "fx.seed power.debt_invoice layer ledger.sprite_art",
    ),
    (
        "fx.debt_invoice.lace",
        "Lace filament",
        "A single enzymatic lace filament of the remodeling front, a thin "
        "copper-ink tendril with fine cilia-like nubs, crawling, tapering "
        "to a bright feeding tip.",
        {"primary": "#c88a50", "secondary": "#6a4020", "accent": "#e0a868"},
        "enzymatic filament",
        "single crawling tendril",
        "fine cilia nubs along the strand",
        "bright feeding tip",
        "A single thin crawling tendril of copper-ink enzymatic lace, "
        "wet dark-orange filament with fine cilia-like nubs along one "
        "side, tapering to a pale glowing feeding tip, slight S-curve of "
        "motion, digesting and deliberate, no tentacle eye, no vine leaves.",
        "fx.seed power.debt_invoice layer lace.art",
    ),
    (
        "fx.debt_invoice.ring",
        "Invoice ring decal",
        "A residue decal of a settled ledger ring: a burnt-in copper ring "
        "stain on the surface, darker at the inked seam, with faint "
        "radial ink bleeds where the ring landed.",
        {"primary": "#c88a50", "secondary": "#6a4020", "accent": "#e0a868"},
        "ink stain on surface",
        "flat ring decal",
        "radial ink bleeds",
        "darker inked seam",
        "A flat ring-shaped stain of copper tallow-ink settled into a "
        "surface, glossy ring mark darker along its inner seam, four faint "
        "radial ink bleeds where the ring landed, top-down decal view, "
        "warm brown-orange tones, a brand and not a tattoo, no letters.",
        "fx.seed power.debt_invoice layer ring_decal.art",
    ),
    (
        "fx.seep_gift.drop",
        "Seep drop",
        "A flying split drop of deep graft seep, a plump green ooze "
        "droplet with a visible split seam down one side, translucent "
        "olive-green with a brighter inner core, mid-air.",
        {"primary": "#8aa860", "secondary": "#4a6830", "accent": "#a8c878"},
        "graft seep",
        "plump flying droplet",
        "split seam down one side",
        "bright inner core",
        "A plump flying droplet of translucent olive-green graft seep with "
        "a visible split seam down one side and a brighter wet inner core, "
        "thick viscous surface with one small satellite bead, organic and "
        "uncomfortably ripe, no water realism, no potion bottle.",
        "fx.seed power.seep_gift layer split.sprite_art",
    ),
    (
        "fx.seep_gift.puddle",
        "Seep puddle decal",
        "A residue decal of a slow wet seep: an irregular olive-green "
        "puddle leaning to one side as if draining coreward, glossy with "
        "a darker settled center and a few satellite drips.",
        {"primary": "#7a9850", "secondary": "#4a6830", "accent": "#a8c878"},
        "wet seep",
        "irregular leaning puddle",
        "darker settled center",
        "satellite drips",
        "An irregular flat puddle of olive-green seep leaning to one side "
        "as if slowly draining, glossy wet surface with a darker settled "
        "center, three small satellite drips at the edges, top-down decal "
        "view, sick and fertile at once, no slime character, no bubbles "
        "cartoon.",
        "fx.seed power.seep_gift layer wet.art",
    ),
    (
        "fx.plate_leash.gloss",
        "Glaze gloss stamp",
        "A trail stamp of culture-glaze smear: a short glossy strand of "
        "pale blue-white glaze peeled from callus, thick and glassy with "
        "stretched tail ends, catching a cold sheen.",
        {"primary": "#d0d8e0", "secondary": "#c0ccd8", "accent": "#f0f4f8"},
        "cured culture-glaze",
        "short glossy smear strand",
        "stretched tapering ends",
        "cold sheen highlight",
        "A short strand of thick glossy culture-glaze smeared through the "
        "air, pale blue-white glassy resin with stretched tapering tail "
        "ends and one cold bright sheen highlight, semi-transparent "
        "edges, cured lacquer made flesh, no paint brush, no liquid "
        "metal.",
        "fx.seed power.plate_leash layer gloss.sprite_art",
    ),
    (
        "fx.plate_leash.glaze",
        "Glaze plate decal",
        "A residue decal of cured glaze: a small irregular plate of "
        "oiled chitin-like glaze, pale blue-white and glassy, flaked at "
        "the edges where it cracked on landing.",
        {"primary": "#d0d8e0", "secondary": "#c0ccd8", "accent": "#f0f4f8"},
        "cured glaze plate",
        "irregular flat plate decal",
        "flaked cracked edges",
        "glassy sheen",
        "A small irregular plate of cured culture-glaze lying flat, pale "
        "blue-white glassy surface like oiled chitin, flaked and cracked "
        "at the edges where it struck, faint cold sheen, top-down decal "
        "view, brittle and pretty, no ice cracks, no snow.",
        "fx.seed power.plate_leash layer glaze.art",
    ),
    (
        "fx.demo.rot_drip",
        "Rot drip",
        "A falling drip of enzymatic rot, a small olive-green ooze droplet "
        "with a stretched top where it let go of the source, dull yellow-"
        "green, slightly stringy.",
        {"primary": "#7a8a3a", "secondary": "#3a4a1a", "accent": "#9aaa4a"},
        "enzymatic rot",
        "small falling droplet",
        "stretched release top",
        "stringy strand",
        "A small falling droplet of dull olive-green enzymatic rot ooze, "
        "stretched at the top where it let go of its source with a thin "
        "stringy strand, matte sickly surface with one darker fleck of "
        "half-dissolved matter, quietly corrosive, no neon sludge, no "
        "smiley face.",
        "fx.seed demo.dripping_rot layer drip.sprite_art",
    ),
    (
        "fx.demo.rot_pile",
        "Rot pile decal",
        "A residue decal of accumulated rot: a slumped mound of olive ooze "
        "settled on the surface, darker at the base, rimmed with a thin "
        "frothier lighter edge and a few fly-speck dots.",
        {"primary": "#6a7a30", "secondary": "#3a4a1a", "accent": "#9aaa4a"},
        "settled rot ooze",
        "slumped flat mound decal",
        "frothy lighter rim",
        "fly-speck dots",
        "A slumped flat mound of olive rot ooze settled onto a surface as "
        "a ground decal, darker saturated ooze at the base, a thin "
        "frothier yellow-green rim where it spread, three tiny dark "
        "fly-speck dots nearby, top-down view, decay made tidy, no bones, "
        "no skulls.",
        "fx.seed demo.dripping_rot layer ooze_pile.art",
    ),
    (
        "fx.demo.gloom_shell",
        "Gloom shell",
        "A lobbed round shell of coalesced gloom, a knobbly dark purple-"
        "violet sphere of compacted shadow-fungus flesh, matte with a "
        "dusky lighter crown, small and dense like a plum pit.",
        {"primary": "#5a4a6a", "secondary": "#2a2030", "accent": "#8a7a9a"},
        "compacted gloom",
        "small knobbly sphere",
        "dusky lighter crown",
        "soft shadow underside",
        "A small dense sphere of coalesced gloom, knobbly dark purple-"
        "violet ball of compacted shadow-fungus flesh, matte surface with "
        "a dusky lighter crown and a soft shadow underneath, slightly "
        "irregular like a plum pit, heavy and silent, no flame fuse, no "
        "metal ball.",
        "fx.seed demo.gloom_explosion layer lob.sprite_art",
    ),
    (
        "fx.demo.maggot",
        "Maggot sprite",
        "A small pale maggot, segmented grubby body in cream-pink tones, "
        "blunt head with dark mouth hooks, arched mid-wriggle, viewed "
        "from the side.",
        {"primary": "#e8c8a8", "secondary": "#c89878", "accent": "#f4e0c8"},
        "maggot tissue",
        "small arched wriggling body",
        "segmented rings",
        "dark mouth hooks",
        "A small cream-pink maggot with a clearly segmented body, blunt "
        "head with two dark mouth hooks, arched mid-wriggle seen from the "
        "side, matte damp skin with faint darker segment lines, honestly "
        "gross and small, not adorable, no eyes, no wings.",
        "fx.seed demo.maggot_detonation layer maggots.art",
    ),
]


def build(world: dict) -> dict:
    concepts = []
    for (art_id, name, description, colors, materials, silhouette_pose,
         features_parts, props_motifs, prompt_body, game_ref) in ENTRIES:
        concepts.append({
            "id": art_id,
            "name": name,
            "category": "effect",
            "description": description,
            "colors": colors,
            "materials": materials,
            "silhouette_pose": silhouette_pose,
            "features_parts": features_parts,
            "props_motifs": props_motifs,
            "world_id": world.get("world_id", WORLD_ID),
            "world_name": world.get("name", WORLD_NAME),
            "slot": "fx",
            "flux_prompt": f"{prompt_body} {TAIL}",
            "prompt_preoptimized": True,
            "batch_group": BATCH_GROUP,
            "asset_kind": ASSET_KIND,
            "game_ref": game_ref,
            "render_mode": RENDER_MODE,
            "size": list(SIZE),
        })
    return {
        "world": world,
        "batch": {
            "name": "Cancellith effect stills for ranged powers, weapons and demo effects",
            "created": "2027-01-01",
            "format": ("Sprite-Codex harness concepts intake ({world, batch, concepts}); "
                       "same shape as sprite_batch_terrain_objects.json"),
            "note": ("Run with prompt rewrite OFF so flux_prompt is used as written. "
                     "One centered still per art id named in the theme fx seed specs; "
                     "all entries render_mode transparent_cutout at 64x64. Do not "
                     "generate multi-frame output; frame sequences are derived in the "
                     "FX tuner."),
            "source_art_ids": "data/themes/cancellith/fx/seeds/*.json via fx/manifest.json",
        },
        "concepts": concepts,
    }


def main() -> None:
    import sys
    if len(sys.argv) != 2:
        raise SystemExit("usage: build_fx_effects_batch.py <terrain batch json>")
    terrain = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = build(terrain["world"])
    dest = Path(__file__).with_name("sprite_batch_fx_effects.json")
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    print(f"wrote {dest} with {len(out['concepts'])} entries")


if __name__ == "__main__":
    main()