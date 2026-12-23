# SkyPowerTV aircraft models: corresponding source

SkyPowerTV draws aircraft with detailed 3D models made from [FlightGear](https://www.flightgear.org/) community
models. Those models, and the conversions we serve, are free software under the GNU General Public License. This
repository holds their corresponding source, or links to it.

## What we serve

The model files we serve (glTF, meshopt geometry and KTX2 textures, about 151 liveries of 37 airframes) are the
conversions published by LiveSFO as
[LiveSFO/fleet-source](https://github.com/LiveSFO/fleet-source), release `index-2026-11-25`. We use them unchanged,
except for any changes listed under "Our changes" below. [SERVED.json](SERVED.json) is their list of these files, with
the SHA-256 of each.

Each release of this repository attaches:

- `livesfo-fleet-source-index-2026-11-25.zip`: their complete corresponding source, paint maps included. It is an
  unchanged copy of their release asset (SHA-256 in the release notes).
- `skypowertv-served-models-<date>.zip`: the model files exactly as we serve them.

## Our changes

### 2026-12-02: Cessna 172 and Cessna 152 (release `fleet-2026-12-02`)

We converted two FlightGear general-aviation models ourselves for the SkyPowerTV player:

| Model | Upstream | Pinned revision | Licence |
| --- | --- | --- | --- |
| Cessna 172P | [c172p-team/c172p](https://github.com/c172p-team/c172p) | `66ae50bd092ab2487caea3f53fbee7640920cdb9` | GPL-2.0 |
| Cessna 152 | [FGMEMBERS/c152](https://github.com/FGMEMBERS/c152) | `b8286b92050c4b77050ea262f6d2dedcc587b219` | GPL-2.0 |

[ga1/](ga1/) holds the complete scripts we used and the exact upstream files (URL + SHA-256 per file) they read:

- `ga-sources.json` and `fetch-ga-sources.mjs`: download the pinned upstream files and verify their hashes.
- `ga-ac3d.mjs`: AC3D geometry reader. `convert-ga.mjs`: builds the two glTF levels of detail. `register-ga.mjs`:
  writes the player's asset entries.
- `SERVED-ga1.json`: SHA-256 of each file we serve. The release attaches them as
  `skypowertv-served-models-2026-12-02-ga1.zip`.

Both upstream licence files contain GPL version 2. No explicit "or any later version" grant was established for these
two models, so we treat them as GPL-2.0-only and keep them in their own files, separate from GPL-3.0 material. Authors
are credited in the upstream README/set files linked above and on SkyPowerTV's credits page.

### 2026-12-22: hangar liveries, far views and repainted airframes (release `fleet-2026-12-22`)

| Folder | What it covers | Licence |
| --- | --- | --- |
| [fg1/](fg1/) | 556 liveries we converted from FlightGear's [FGData](https://gitlab.com/flightgear/fgdata) at `6da063069809cb53f2674fa309fbf38e8aeeea54` and [FGAddon](https://svn.code.sf.net/p/flightgear/fgaddon/) revision 21990 | GPL-2.0-only |
| [fleet1/](fleet1/) | 765 files made from the models in SERVED.json: unpainted airframes, simplified far views and repainted or relinked descriptors | GPL-2.0-or-later; the 767s GPL-3.0 |
| [ga1/](ga1/) | Piper PA-28, Pilatus PC-12 and Embraer ERJ 145 added; scripts updated | GPL-2.0-only |

- `SERVED-*.json`: SHA-256 of each file we serve, with its authors and pinned upstream files.
- `fg1/fg-sources.json`: every upstream FGData file used, with its git blob id. `fg1/convert-fg.mjs` and
  `fg1/livery-batch.mjs` convert them; `import-batch.mjs` and `to-shared-base.mjs` share one airframe between liveries.
- `fleet1/lod.mjs` makes the unpainted and far-view files. `fleet-vector-render.py` and `pack-fleet-liveries.mjs` paint
  the schemes in `fleet-liveries.json`; `fg1/livery3c-generator.py` and the two `repair-*.py` scripts correct paint.
- The release attaches the files as `skypowertv-served-models-2026-12-22-fg1.zip` (SHA-256 `970ca9ea392bb6c4287f78ef4d9e1457a592a9ccae8ec6e476a9b21f22a27f25`)
  and `skypowertv-served-models-2026-12-22-fleet1.zip` (SHA-256 `61a66ddba6e27f01cb0744df84450ffac9ec3be265c6a52ce0208d2d651d9914`).

The scripts expect three.js r170 at `vendor/` and the npm packages named at the top of each file, and were run
from the folder that holds `models/fleet/`. We changed the upstream files on 2026-12-01 to 2026-12-22: exterior parts
only, converted to glTF, simplified, and textures repacked as KTX2. FGData's README says "GNU GPL" and its licence
file is version 2; we treat those models as GPL-2.0-only. They come with no warranty.

## Not part of these models

The SkyPowerTV player, its services and its data are separate works. They load these files but are not part of them.

## Written offer

The upstream FlightGear files are linked from LiveSFO's `UPSTREAM-LINKS.json` and our `fg-sources.json` and
`ga-sources.json`, not copied. For at least three years
after we last serve these models, we will give anyone who asks a complete machine-readable copy of their
corresponding source, including those upstream files. We will charge no more than the cost of physically
distributing it. To ask, open an issue on this repository.

## Licences and credits

- The models and conversions: the GNU General Public License, version 2 ([COPYING](COPYING)), and version 3
  ([COPYING.GPL-3.0](COPYING.GPL-3.0)) for the Boeing 767s. Some upstream
  notices add "or any later version". Each package's notices are in LiveSFO's source archive.
- Liveries traced from photos: adapted from photos under CC BY 2.0, CC BY 4.0, CC0 or the public domain. SERVED.json
  names each photo, its author and its licence, and SkyPowerTV's credits page lists them.
- Airline names, logos and liveries are trademarks of their owners. The GPL doesn't license them. The liveries are
  recreations, not official artwork, shown only to identify the airline operating a flight. Sky Power Services is
  not affiliated with any airline, any aircraft manufacturer, LiveSFO or the FlightGear project. Not for navigation.
