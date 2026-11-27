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

None yet. When we change a model, for example by making simplified versions for distant aircraft, the scripts and
changed files will go here, with a dated release.

## Not part of these models

The SkyPowerTV player, its services and its data are separate works. They load these files but are not part of them.

## Written offer

The upstream FlightGear files are linked from LiveSFO's `UPSTREAM-LINKS.json`, not copied. For at least three years
after we last serve these models, we will give anyone who asks a complete machine-readable copy of their
corresponding source, including those upstream files. We will charge no more than the cost of physically
distributing it. To ask, open an issue on this repository.

## Licences and credits

- The models and conversions: the GNU General Public License, version 2 ([COPYING](COPYING)). Some upstream
  notices add "or any later version". Each package's notices are in LiveSFO's source archive.
- Liveries traced from photos: adapted from photos under CC BY 2.0, CC BY 4.0, CC0 or the public domain. SERVED.json
  names each photo, its author and its licence, and SkyPowerTV's credits page lists them.
- Airline names, logos and liveries are trademarks of their owners. The GPL doesn't license them. The liveries are
  recreations, not official artwork, shown only to identify the airline operating a flight. Sky Power Services is
  not affiliated with any airline, any aircraft manufacturer, LiveSFO or the FlightGear project. Not for navigation.
