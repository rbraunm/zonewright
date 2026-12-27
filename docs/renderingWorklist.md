# Rendering fidelity: calibration standing

How the client renders what is done is in [clientRendering.md](clientRendering.md); `calibrateShot` measures the remaining difference against claudelink shots of Claude's spare RoF2 client, and `getToolingStatus` lists every shot's latest run.

Live-only content (models, looks, and textures the RoF2 client lacks) is not rendered: placement lists it and moves on. A difference that remains for RoF2-era content whose data matches the Peridot server's database is a renderer bug.

## Standing

One row per planned set of spare shots (the `calibrate-renderer` skill), from their latest runs.

| Shots | Mean difference (of 255) | Largest causes |
|---|---|---|
| Camera, noon: Freeport West street `shot_20261011-234424-445490`, `-234434-724934`, `-234445-553097`, `-234452-047707`, `-234507-107958`, `-234513-084801`, `shot_20261012-000828-536494`; Highpass Hold bridge `shot_20261011-221118-397856` (13:31), `-234615-661730`, `-234555-970426`, `-234624-871124` | 7.3 to 11.3, Highpass Hold's view from 95 up 14.2 (31.2 to 9.4 over the first eight before the MPL fix) | Geometry aligned in every sheet; ground and wall texture detail; Highpass Hold's fall mist; nameplates |
| Time of day, Freeport West street: 1:00 `shot_20261011-234647-563050`, 5:57 `-234653-461871`, 9:30 `-234658-815281`, 18:10 `-234704-610262`, 21:00 `-234709-521832`, 22:00 `-234219-133231` | 14.7, 12.3, 4.5, 5.7, 3.1, 2.9 | 1:00 taken in the no-moon state (clientRendering.md, Calibration); 5:57 dawn light |
| Time of day, Highpass Hold bridge: 1:00 `shot_20261011-234539-316845`, 5:57 `-234545-170926`, 9:30 `-234550-993948`, 18:10 `-234601-379850`, 21:00 `-234606-297188` | 18.9, 16.5, 9.7, 14.9, 6.6 | 1:00 in the no-moon state; dawn and dusk light on the cliffs (the sun below the horizon) |
| Time of day, Crescent Reach from 400 up: 1:00 `shot_20261011-234809-225494`, 5:57 `-234814-956064`, 9:30 `-234820-498557`, 12:00 `-234802-737437`, 18:10 `-234825-850198`, 21:00 `-234831-271855`, 1:12 moonlit `shot_20261012-001804-433067` | 6.0 to 7.5 | Waterfall color (the client's is bluer and brighter), tree cards |
| Night, moonlit (stepped from 18:10): `shot_20261012-000911-774579`, `shot_20261012-001726-469500`, `shot_20261012-001740-942626`, `shot_20261012-000002-076903`, `-000007-855570` | 2.3 to 6.3 | Small; the moon's direction (21:00 drew 1.4 with the light's direction taken an hour on, 3.1 at the clock) |
| Night, jumped from midday (no moon): `shot_20261012-000839-826747`, `shot_20261011-221243-381712` | 13.0, 12.5 | The client lights no moon after a jump; the preview draws the moonlit state |
| Carried Torch: `shot_20261012-000541-097385` (street), `shot_20261012-000525-043237` (bridge, no-moon state) | 4.8, 15.8 | The bridge shot's missing moon |
| Back faces, Freeport West passage: `shot_20261012-000030-964124`, `-000042-930152` | 4.5, 1.8 (26.7, 13.3 drawing back faces) | Settled: the client culls them |
| Back faces, East Freeport single-faced window grille, front `shot_20261013-035140-291105` and behind `-035148-612667` | 14.1, 12.6 | Settled: the client culls an alpha-tested card's back; the differences are the room's MPL light |
| Back faces, canyonhousing's one-sided placed fall (`obj_lanternfalls.mod`) from behind: inside the hall `shot_20261016-003108-956326`, top terrace `-003046-676228` | Not run through `calibrateShot` (looked at) | Settled: the client does not draw a placed model's liquid from behind |
| Back faces, canyonhousing's falls rebuilt with a reversed twin on each face, in two parts: front `shot_20261019-160822-387161`, inside the hall `-160834-247650`, side-on `-160844-351532` | Not run through `calibrateShot` (looked at) | Settled: drawn from every side with a back face of its own |
| Fog, Crescent Reach: `shot_20261011-235924-938651` (noon), `-235931-060369` (21:00), `shot_20261011-234743-528063`, `-234732-360190` | 3.9, 3.9, 2.4, 6.9 | Small |
| Water and emitters, Highpass Hold fall pool: `shot_20261012-000203-553938` | 12.2 | The fall's mist whiter in the client |
| Water, canyonhousing's river from 3.7 units over it: flat before `shot_20261019-225132-145107`, rippled after `shot_20261019-230230-673222`, and from the real export, the river `shot_20261020-030346-955136` and the pool under the falls `shot_20261020-030357-547567` | Not run through `calibrateShot` (looked at) | Settled: the DDS header mip count of the water's normal and cube maps (docs/clientRendering.md, DDS headers) |

## Open work

What the preview does not yet draw as the client does, the rules not yet confirmed against the RoF2 client, and what is parked are the issues of the Jira epic [ZW-1](https://unseencolor.atlassian.net/browse/ZW-1).
