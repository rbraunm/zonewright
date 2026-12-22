import json
import sys

import numpy
import pytest
from conftest import repositoryRoot, writePNG
from PIL import Image

sys.path.insert(0, str(repositoryRoot / "server"))
import viewCells
import viewScores
import zonePasses

zoneLight = {
  "ambientColor": [0.5, 0.5, 0.5], "specialAmbientColor": [0, 0, 0], "bounceColor": [0.2, 0.2, 0.2], "sunColor": [0.6, 0.6, 0.6], "sunAzimuthDegrees": 120,
  "sunElevationDegrees": 40, "fogColor": [0.5, 0.6, 0.8], "fogStart": 200, "fogEnd": 2000, "fogDensity": 0.33, "fogOn": False, "minClip": 50, "maxClip": 3000,
  "newEngineZone": False,
}


def sealedPass(candidates=("start", "first", "second"), views=("near", "far", "side")):
  record = zonePasses.newPass("C:/zone.blend", "cliffs that read as rock", ["canyon"], [{"name": view} for view in views])
  for name in candidates:
    zonePasses.addCandidate(record, name, f"checkpoint {name}", {view: f"{name} {view}.png" for view in views})
  return record, zonePasses.seal(record)


def letterOf(sealed, view, name):
  return next(letter for letter, candidate in sealed[view].items() if candidate == name)


def testSkyCellsReadBackAsPacked():
  cells = numpy.array([[True, False, True, False, False], [False] * 5, [False, False, False, False, True]])
  assert (viewCells.unpacked(viewCells.packed(cells)) == cells).all()


def testViewMeasuresTellBigShapesFromTextureAndLeaveOutTheSky(tmp_path):
  noise = numpy.random.default_rng(1).integers(90, 166, (360, 640, 1)).repeat(3, axis=2).astype(numpy.uint8)
  halves = noise // 2
  halves[:, 320:] += 100
  sky = numpy.zeros((36, 64), dtype=bool)
  facts = {"materials": 2, "largestMaterialShare": 0.5, "relief": 4.0, "sky": viewCells.packed(sky)}
  Image.fromarray(noise).save(tmp_path / "noise.png")
  Image.fromarray(halves).save(tmp_path / "halves.png")
  flat, split = (viewScores.measureView(tmp_path / name, facts) for name in ("noise.png", "halves.png"))
  assert flat["massContrast"] < 2 < 15 < split["massContrast"]
  sky[:, 32:] = True
  assert viewScores.measureView(tmp_path / "halves.png", facts | {"sky": viewCells.packed(sky)})["massContrast"] < 2
  assert viewScores.measureView(tmp_path / "halves.png", facts | {"sky": viewCells.packed(numpy.ones((36, 64), dtype=bool))}) is None


def testStandingsRankAViewAmongTheClientsAndRegionsFromTheWeakest(tmp_path):
  middling = {"materials": 5, "largestMaterialShare": 0.5, "relief": 10, "massContrast": 10, "colorSpread": 10}
  views = [{"measures": {name: value * scale for name, value in middling.items()}} for scale in (0.5, 1, 1.5)]
  (tmp_path / "zone.json").write_text(json.dumps({"views": views}), encoding="utf-8")
  reference = viewScores.Reference(tmp_path)
  each, level = reference.standings(middling)
  assert set(each.values()) == {50} and level == 50
  best, _ = reference.standings({"materials": 9, "largestMaterialShare": 0.1, "relief": 90, "massContrast": 90, "colorSpread": 90})
  assert set(best.values()) == {100}
  swept = lambda region, level: {"region": region, "standing": level, "standings": dict.fromkeys(viewScores.measures, level) | {"relief": level - 5}}
  rows = viewScores.byRegion([swept("hub", 70), swept("hub", 60), swept("canyon", 20)], [swept("canyon", 12), swept("hub", 65)])
  assert [(row["region"], row["standing"], row["weakest"], row["change"]) for row in rows] == [("canyon", 20, "relief", 8), ("hub", 65, "relief", 0)]


def testAPassKeepsWhatTheJudgePrefersAndTheStartOnTies():
  record, sealed = sealedPass()
  assert all(sorted(letters.values()) == ["first", "second", "start"] for letters in sealed.values())
  preferred = zonePasses.tally(record, {"near": letterOf(sealed, "near", "first"), "far": letterOf(sealed, "far", "first"), "side": "same"}, [])
  assert preferred["winner"] == "first" and preferred["wins"] == {"start": 0, "first": 2, "second": 0} and preferred["picks"]["side"] == "same"
  tied = zonePasses.tally(record, {"near": letterOf(sealed, "near", "first"), "far": letterOf(sealed, "far", "start"), "side": "same"}, [])
  assert tied["winner"] == "start"
  assert zonePasses.tally(record, dict.fromkeys(sealed, "same"), [])["winner"] == "start"


def testAViewACandidateBreaksIsNoWinForItUnlessTheStartBreaksItToo():
  record, sealed = sealedPass()
  verdicts = {"near": letterOf(sealed, "near", "start"), "far": letterOf(sealed, "far", "first"), "side": letterOf(sealed, "side", "first")}
  assert zonePasses.tally(record, verdicts, [])["winner"] == "first"
  brokenFirst = {"view": "far", "letter": letterOf(sealed, "far", "first")}
  held = zonePasses.tally(record, verdicts, [brokenFirst])
  assert held["winner"] == "start" and held["wins"]["first"] == 1 and held["toFix"] == []
  both = [brokenFirst, {"view": "far", "letter": letterOf(sealed, "far", "start")}]
  kept = zonePasses.tally(record, verdicts, both)
  assert kept["winner"] == "first" and kept["toFix"] == [brokenFirst]


def testAPassRefusesHalfAVerdictAndAStaleSeal():
  record, sealed = sealedPass()
  with pytest.raises(ValueError, match=r"\['far', 'side'\] missing"):
    zonePasses.tally(record, {"near": "same"}, [])
  with pytest.raises(ValueError, match="'Z' is no picture of view 'near'"):
    zonePasses.tally(record, dict.fromkeys(sealed, "same") | {"near": "Z"}, [])
  zonePasses.addCandidate(record, "third", "checkpoint third", {})
  with pytest.raises(ValueError, match="was not judged since"):
    zonePasses.tally(record, dict.fromkeys(sealed, "same"), [])
  with pytest.raises(ValueError, match="at most 4"):
    zonePasses.requireNewCandidate(record, "fourth")
  with pytest.raises(ValueError, match="nothing to compare"):
    sealedPass(candidates=("start",))


async def sweptScene(session, folder):
  await session.expectSuccess("newFile", {"discardUnsavedChanges": True})
  await session.expectSuccess("createTerrainGrid", {"name": "ground", "size": [600, 600], "spacing": 20, "location": [0, 0, 0], "collection": "terrain"})
  writePNG(folder / "dirt.png", 8, 8, (120, 90, 60, 255))
  await session.expectSuccess("createMaterial", {"name": "dirt", "diffuseTexture": str(folder / "dirt.png")})
  await session.expectSuccess("assignMaterial", {"objectName": "ground", "materialName": "dirt"})
  await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "butte", "size": [80, 80, 90], "location": [120, 120, 45]})
  await session.expectSuccess("assignMaterial", {"objectName": "butte", "materialName": "dirt"})
  await session.expectSuccess("placeLights", {"lights": [{"name": "lamp", "position": [40, 40, 12], "color": [1, 0.6, 0.3], "radius": 90}]})
  await session.expectSuccess("setZoneProperties", zoneLight)
  for name, outline, access in (("valley", [[-280, -280], [280, -280], [280, 280], [-280, 280]], "play"), ("corner", [[-280, -280], [-100, -280], [-100, -100], [-280, -100]], "play"), ("rim", [[200, 200], [280, 200], [280, 280], [200, 280]], "view")):
    await session.expectSuccess("createRegion", {"name": name, "outline": outline, "bottom": -10, "top": 300, "intent": name, "access": access})
  await session.expectSuccess("saveFile", {"path": str(folder / "swept.blend"), "replaceExisting": True})


def testViewsFromOnePreviewMatchThoseRenderedAlone(stageBlenderServer, tmp_path):
  views = [{"eye": [-200, -200, 12], "target": [120, 120, 40]}, {"eye": [30, 10, 12], "target": [40, 40, 10]}, {"eye": [-200, -200, 12], "target": [-280, -280, 12]}]

  async def steps(session):
    await sweptScene(session, tmp_path)
    alone = [(await session.expectSuccess("renderView", {"view": view, "guides": False}))["outputPath"] for view in views]
    together = (await session.expectSuccess("runPython", {"code": (
      "import bridgeSweep, bridgeCommands\n"
      f"result = bridgeSweep.renderViews({views!r}, {[str(tmp_path / f'{index}.png') for index in range(3)]!r}, bridgeCommands.previewZone(None), None, None, True, [960, 540])"
    )}))["result"]["views"]
    return alone, together

  alone, together = stageBlenderServer.session(steps)
  for path, shared in zip(alone, together, strict=True):
    assert (numpy.asarray(Image.open(path)) == numpy.asarray(Image.open(shared["outputPath"]))).all()
  first, second, third = (shared["facts"] for shared in together)
  assert first["models"] == 1 and first["placedShare"] > 0.01 and third["placedShare"] == 0
  assert 0 < third["skyShare"] < 1 and second["largestMaterial"] == "dirt" and second["largestMaterialShare"] == 1


def testAPassGoesFromTheSweepToTheJudgesPick(stageBlenderServer, tmp_path):
  reference = stageBlenderServer.toolingRoot / "sweeps" / "reference"
  measures = {"materials": 3, "largestMaterialShare": 0.6, "relief": 5, "massContrast": 8, "colorSpread": 8}

  async def steps(session):
    await sweptScene(session, tmp_path)
    unswept = await session.expectError("startPass", {"goal": "a goal", "regions": ["valley"]})
    unmeasured = await session.expectError("sweepZone", {})
    reference.mkdir(parents=True)
    (reference / "zone.json").write_text(json.dumps({"views": [{"measures": measures}]}), encoding="utf-8")
    swept = await session.expectSuccess("sweepZone", {"perRegion": 2})
    again = await session.expectSuccess("sweepZone", {})
    started = await session.expectSuccess("startPass", {"goal": "a tower to steer by", "regions": ["corner"]})
    twice = await session.expectError("startPass", {"goal": "another", "regions": ["valley"]})
    outcomes = []
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "tower", "size": [30, 30, 200], "location": [-190, -190, 100]})
    await session.expectSuccess("keepVariant", {"name": "tower"})
    afterVariant = await session.expectSuccess("runPython", {"code": "result = 'tower' in bpy.data.objects"})
    judged = await session.expectSuccess("judgePass", {})
    recordPath = next((stageBlenderServer.toolingRoot / "passes").glob("*/*.json"))
    sealed = json.loads(recordPath.read_text(encoding="utf-8"))["seal"]
    ended = await session.expectSuccess("endPass", {"verdicts": {view: letterOf(sealed, view, "tower") for view in judged["views"]}, "notes": "the floor is bare"})
    afterEnd = await session.expectSuccess("runPython", {"code": "result = 'tower' in bpy.data.objects"})
    await session.expectSuccess("startPass", {"goal": "no tower", "regions": ["corner"]})
    await session.expectSuccess("deleteObjects", {"names": ["tower"]})
    await session.expectSuccess("keepVariant", {"name": "bare", "another": False})
    judgedAgain = await session.expectSuccess("judgePass", {})
    reverted = await session.expectSuccess("endPass", {"verdicts": dict.fromkeys(judgedAgain["views"], "same")})
    afterRevert = await session.expectSuccess("runPython", {"code": "result = 'tower' in bpy.data.objects"})
    history = await session.expectSuccess("getPasses", {})
    return unswept, unmeasured, swept, again, started, twice, afterVariant["result"], judged, ended, afterEnd["result"], reverted, afterRevert["result"], history

  unswept, unmeasured, swept, again, started, twice, afterVariant, judged, ended, afterEnd, reverted, afterRevert, history = stageBlenderServer.session(steps)
  assert "Sweep the zone first" in unswept and "surveyClientViews" in unmeasured and "A pass is in progress" in twice
  # Only the regions players enter are looked from, the corner by its own eyes, and the same eyes look again.
  assert {row["region"]: row["views"] for row in swept["regions"]} == {"valley": 2, "corner": 2}
  assert {row["region"]: row["change"] for row in again["regions"]} == {"valley": 0, "corner": 0}
  assert started["views"][:2] == ["corner1", "corner2"] and set(started["views"][2:]) <= {"valley1", "valley2"}
  assert afterVariant is False and judged["letters"] == ["A", "B"] and judged["regions"] == {"corner": "corner"}
  assert ended["kept"] is True and ended["winner"] == "tower" and afterEnd is True
  assert reverted["kept"] is False and afterRevert is True
  assert [(entry["goal"], entry["ended"]["winner"]) for entry in history["passes"]] == [("a tower to steer by", "tower"), ("no tower", "start")]


def testAPassSeesANightCameraAtNight(stageBlenderServer, tmp_path):
  reference = stageBlenderServer.toolingRoot / "sweeps" / "reference"
  measures = {"materials": 3, "largestMaterialShare": 0.6, "relief": 5, "massContrast": 8, "colorSpread": 8}
  view, night = {"eye": [-200, -200, 12], "target": [120, 120, 40]}, {"hour": 1, "minute": 0}

  async def steps(session):
    await sweptScene(session, tmp_path)
    await session.expectSuccess("setZoneProperties", {"sky": {"type": "default", "hour": 12, "minute": 0}})
    await session.expectSuccess("saveReviewCamera", {"name": "noon", "note": "by day", "view": view})
    await session.expectSuccess("saveReviewCamera", {"name": "late", "note": "by night", "view": view, "sky": night})
    await session.expectSuccess("saveFile", {})
    reference.mkdir(parents=True, exist_ok=True)
    (reference / "zone.json").write_text(json.dumps({"views": [{"measures": measures}]}), encoding="utf-8")
    await session.expectSuccess("sweepZone", {"perRegion": 1, "chooseAgain": True})
    started = await session.expectSuccess("startPass", {"goal": "a goal", "regions": ["corner"], "cameras": ["noon", "late"]})
    alone = (await session.expectSuccess("renderView", {"view": {"camera": "late"}, "guides": False}))["outputPath"]
    await session.expectSuccess("endPass", {"ownerChose": "start"})
    return started, alone

  started, alone = stageBlenderServer.session(steps)
  record = next(json.loads(path.read_text(encoding="utf-8")) for path in (stageBlenderServer.toolingRoot / "passes").glob("*/*.json") if started["pass"] in path.name)
  pictures = {name: numpy.asarray(Image.open(path)).astype(float) for name, path in record["candidates"]["start"]["renders"].items()}
  assert pictures["late"].mean() < 0.6 * pictures["noon"].mean()
  # The pass draws smaller pictures than renderView, of the same light.
  assert abs(pictures["late"].mean() - numpy.asarray(Image.open(alone)).mean()) < 1.5
