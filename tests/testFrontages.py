import struct
import sys
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import eqArchive
import eqgFiles
from conftest import writePNG
from testCliffsAndPlanting import cliff, stepScene

housing = {"role": "featured", "intent": "a row by a front", "placement": "world", "plotBudget": {"player": 1, "guild": 0}}
roles = ("wall", "trim", "roof", "inner", "door", "window", "wood", "floor")
readFront = """
import json, numpy
owner = bpy.data.objects[objectName]
mesh = owner.data
glow = mesh.attributes.get("zonewrightGlow")
values = numpy.zeros(len(mesh.vertices) * 4, dtype=numpy.float32)
if glow is not None:
  glow.data.foreach_get("color", values)
values = values.reshape(-1, 4)[:, :3]
result = {
  "vertices": [list(vertex.co) for vertex in mesh.vertices], "glow": values.round(4).tolist(), "sources": json.loads(owner.get("zonewrightGlowSources", "[]")),
  "faces": [{"normal": list(face.normal), "center": list(face.center), "vertices": list(face.vertices), "area": face.area, "material": owner.material_slots[face.material_index].material.name} for face in mesh.polygons],
}
"""
# Before the wall of the step scene, whose floor lies at 0 south of y = 40, and looking away from it.
front = {
  "name": "row", "path": [[-60, 0], [60, 0]], "floor": 0.5, "facing": "right", "materials": {role: f"{role}Look" for role in roles}, "depth": 60,
  "storeys": [{"bays": ["arch", "door", "arcade", "arcade", "window"]}, {"bays": ["gap", "twin", "gap"], "setBack": 20}],
}


async def frontScene(session, tmp_path):
  await stepScene(session, tmp_path)
  for index, role in enumerate(roles):
    writePNG(tmp_path / f"{role}.png", 8, 8, (100 + index * 10, 90, 60, 255))
    await session.expectSuccess("createMaterial", {"name": f"{role}Look", "diffuseTexture": str(tmp_path / f"{role}.png")})


def testFrontageLooksOutAndItsOpeningsGoIn(stageBlenderServer, tmp_path):
  async def steps(session):
    await frontScene(session, tmp_path)
    built = await session.expectSuccess("buildFrontage", front)
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'row'" + readFront}))["result"]
    walked = await session.expectSuccess("walkRoute", {"path": [[24, -30, 0], [24, -12, 0.5], [24, 12, 0.5], [0, 12, 0.5]]})
    again = await session.expectSuccess("buildFrontage", {"name": "row", "depth": 50})
    turned = await session.expectSuccess("buildFrontage", {"name": "back", "like": "row", "path": [[60, -60], [-60, -60]], "floor": 0.5, "facing": "left"})
    mirrored = (await session.expectSuccess("runPython", {"code": "objectName = 'back'" + readFront}))["result"]
    kept = await session.expectSuccess("getRockAndPlanting", {})
    return built, mesh, walked, again, turned, mirrored, kept

  built, mesh, walked, again, turned, mirrored, kept = stageBlenderServer.session(steps)
  assert built["rebuilt"] is False and built["length"] == 120 and built["rockInOpenings"] == []
  # The arch, the door, and each arcade bay hold a light; windows shine themselves.
  assert built["lights"] == 4 == len(mesh["sources"])
  wall = [face for face in mesh["faces"] if face["material"] == "wallLook"]
  # The street's face is the wall at y = 0, looking to -y, save where it is cut open.
  street = sum(face["area"] for face in wall if abs(face["center"][1]) < 1e-3 and face["normal"][1] < -0.99)
  assert 0.5 * 120 * 32 < street < 120 * (0.5 + 28 + 4 + 16) * 0.95
  # Behind the arcade's openings lies its walk, 18 deep past a wall 3 thick, floored at the storey's floor.
  walk = [face for face in mesh["faces"] if face["material"] == "floorLook" and face["center"][1] > 3]
  assert max(face["center"][1] for face in walk) > 17 and all(abs(face["center"][2] - 0.5) < 1e-3 and face["normal"][2] > 0.99 for face in walk)
  assert walked["verdict"] == "passes"
  # The storey above stands back by its set back on a floor of its own.
  upper = [face for face in wall if face["center"][2] > 0.5 + 28 + 5 and face["normal"][1] < -0.99]
  assert {round(face["center"][1], 2) for face in upper} == {20.0} and all(-30 < face["center"][0] < 30 for face in upper)
  assert again["rebuilt"] is True and turned["lights"] == built["lights"]
  # Drawn the other way and faced the other side, it looks the same way, no face turned about.
  outward = lambda faces, y: sum(face["area"] * face["normal"][1] for face in faces if face["material"] == "wallLook" and abs(face["center"][1] - y) < 1e-3)
  assert abs(outward(mirrored["faces"], -60) - outward(mesh["faces"], 0)) < 1 and outward(mesh["faces"], 0) < 0
  assert [entry["name"] for entry in kept["frontages"]] == ["back", "row"] or [entry["name"] for entry in kept["frontages"]] == ["row", "back"]


def testFrontageRefusesWhatCannotStand(stageBlenderServer, tmp_path):
  async def steps(session):
    await frontScene(session, tmp_path)
    missing = await session.expectError("buildFrontage", {"name": "row", "floor": 0})
    kind = await session.expectError("buildFrontage", front | {"storeys": [{"bays": ["porch"]}]})
    tall = await session.expectError("buildFrontage", front | {"storeys": [{"bays": ["grand"]}]})
    narrow = await session.expectError("buildFrontage", front | {"path": [[-20, 0], [20, 0]]})
    stairs = await session.expectError("buildFrontage", front | {"storeys": [{"bays": ["stairs", "wall"]}, {"bays": ["wall"], "setBack": 20}]})
    look = await session.expectError("buildFrontage", front | {"materials": {"wall": "rock"}})
    await session.expectSuccess("setZoneHousing", housing)
    await session.expectSuccess("placePlot", {"address": "1 Row", "center": [0, -40], "facingDegrees": 180, "size": [40, 40]})
    plot = await session.expectError("buildFrontage", front | {"apron": 30})
    near = await session.expectSuccess("buildFrontage", front | {"path": [[-60, 35], [60, 35]]})
    return missing, kind, tall, narrow, stairs, look, plot, near

  missing, kind, tall, narrow, stairs, look, plot, near = stageBlenderServer.session(steps)
  assert "needs its facing, path, storeys" in missing and "a bay is one of" in kind and "leaves no wall under the top at 28" in tall
  assert "too narrow" in narrow and "leave a gap over them" in stairs and "missing ['door'" in look and "['1 Row']" in plot
  # Set into the wall that rises from y = 40, its deep openings are full of rock and its shallow ones are not.
  assert {entry["kind"] for entry in near["rockInOpenings"]} == {"arch", "arcade"}


def testFrontageLightFallsOffIsShutOutAndShips(stageBlenderServer, tmp_path):
  archivePath = tmp_path / "lamplit.eqg"

  async def steps(session):
    await frontScene(session, tmp_path)
    await session.expectSuccess("buildFrontage", front)
    await session.expectSuccess("bakeShade", {"strength": 0.5, "rays": 8})
    lit = {name: (await session.expectSuccess("runPython", {"code": f"objectName = '{name}'" + readFront}))["result"] for name in ("row", "ground")}
    await session.expectSuccess("projectUVs", {"objectName": "ground", "method": "box", "worldUnitsPerRepeat": 64})
    await session.expectSuccess("saveFile", {"path": str(tmp_path / "lamplit.blend")})
    await session.expectSuccess("exportZone", {"path": str(archivePath), "purpose": "test"})
    await session.expectSuccess("bakeShade", {"strength": 0})
    dark = (await session.expectSuccess("runPython", {"code": "objectName = 'ground'" + readFront}))["result"]
    return lit, dark

  lit, dark = stageBlenderServer.session(steps)
  ground = {tuple(numpy.round(vertex, 3)[:2]): glow for vertex, glow in zip(lit["ground"]["vertices"], lit["ground"]["glow"])}
  # The arch's light, deep in it before the middle of its bay at -49, falls on the ground before it and not on the ground behind the row.
  assert ground[(-50, 0)][0] > ground[(-50, -10)][0] > ground[(-50, -20)][0] > 0 and ground[(-50, 30)] == [0, 0, 0] and ground[(-50, -100)] == [0, 0, 0]
  # Warm: more red than green than blue.
  assert ground[(-50, 0)][0] > ground[(-50, 0)][1] > ground[(-50, 0)][2]
  window = [index for face in lit["row"]["faces"] if face["material"] == "windowLook" and abs(face["center"][1] - 1.6) < 1e-3 for index in face["vertices"]]
  assert window and min(lit["row"]["glow"][index][0] for index in window) > 0.94
  assert not numpy.any(dark["glow"])
  archive = eqArchive.EQArchive(archivePath)
  terrain = eqgFiles.parseModel(archive.read("ter_lamplit.ter"), "ter_lamplit.ter")
  data = archive.read("ter_lamplit.lit")
  colors = numpy.frombuffer(data, dtype="<u4", count=struct.unpack_from("<I", data, 4)[0], offset=8)
  positions = numpy.array(terrain["vertices"])[:, :3]
  assert len(colors) == len(positions)
  # The ground's own vertex ships the light it was baked, as bytes.
  shipped = colors[(numpy.abs(positions - [-50, 0, 0]) < 1e-3).all(axis=1)]
  assert len(shipped) and {(int(color) >> 16 & 255, int(color) >> 8 & 255, int(color) & 255) for color in shipped} == {tuple(int(round(channel * 255)) for channel in ground[(-50, 0)])}


def testCliffGoesBackRoundAFrontAndHangsOverIt(stageBlenderServer, tmp_path):
  async def steps(session):
    await frontScene(session, tmp_path)
    await session.expectSuccess("buildCliff", cliff)
    before = await session.expectSuccess("buildFrontage", front | {"path": [[-60, 10], [60, 10]], "storeys": front["storeys"][:1]})
    await session.expectSuccess("buildCliff", {"name": "cliff"})
    after = await session.expectSuccess("buildFrontage", {"name": "row"})
    rock = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readFront}))["result"]
    return before, after, rock

  before, after, rock = stageBlenderServer.session(steps)
  assert before["rockInOpenings"] and after["rockInOpenings"] == []
  foremost = lambda low, high: min((y for x, y, z in rock["vertices"] if abs(x) < 45 and low < z < high), default=float("inf"))
  # Behind the front the rock stands past the back of its deepest opening; over it, it hangs out in front of that.
  assert foremost(2, 32) > 10 + 21 > foremost(60, 100)


def testACliffWhoseLowestBedIsTallerThanTheFrontStillGoesBackRoundIt(stageBlenderServer, tmp_path):
  tall = front | {"storeys": [{"bays": ["arch", "door", "arcade", "arcade", "window"], "height": 44, "parapet": 0}]}
  # Where the cliff first meets lines going in over the front's middle, just under its top at 44.5.
  meets = """
import mathutils
owner = bpy.data.objects["cliff"]
result = []
for x in range(-40, 41, 10):
  hit = owner.ray_cast(mathutils.Vector((x, -60, 40)), mathutils.Vector((0, 1, 0)))
  result.append(hit[1].y if hit[0] else None)
"""

  async def steps(session):
    await frontScene(session, tmp_path)
    await session.expectSuccess("buildCliff", cliff | {"shape": {"bed": {"height": [58, 62]}}})
    before = (await session.expectSuccess("runPython", {"code": meets}))["result"]
    await session.expectSuccess("buildFrontage", tall)
    await session.expectSuccess("buildCliff", {"name": "cliff"})
    return before, (await session.expectSuccess("runPython", {"code": meets}))["result"]

  before, after = stageBlenderServer.session(steps)
  # The front is 60 deep from its face at y = 0.
  assert max(before) < 60 < min(after)


def testParapetsStopWhereTheFrontTurns(stageBlenderServer, tmp_path):
  court = front | {"name": "court", "path": [[-60, -60], [-60, 0], [60, 0], [60, -60]], "depth": 40, "storeys": [{"bays": ["wall"] * 6, "parapet": 4}]}

  async def steps(session):
    await frontScene(session, tmp_path)
    await session.expectSuccess("buildFrontage", court)
    return (await session.expectSuccess("runPython", {"code": "objectName = 'court'" + readFront}))["result"]

  mesh = stageBlenderServer.session(steps)
  # The caps of the parapets, over the roof at 28.5: along the three sides of the court, and none running back over the roofs behind.
  caps = [face["center"] for face in mesh["faces"] if abs(face["center"][2] - 32.5) < 1e-3 and face["normal"][2] > 0.99]
  assert caps and not [center for center in caps if center[1] > 4 or abs(center[0]) > 64 and center[1] > -55]


def testNoTwoFacesShareAPlaceWhereTheFrontTurns(stageBlenderServer, tmp_path):
  turning = {**front, "name": "tower", "path": [[-20, 0], [-20, -40], [20, -40], [20, 0]], "facing": "right", "depth": 19.9, "storeys": [
    {"bays": ["window", "window", {"kind": "door", "out": 2}, {"kind": "window", "rise": 6}, "window", "window"]}]}

  async def steps(session):
    await frontScene(session, tmp_path)
    await session.expectSuccess("buildFrontage", turning)
    return (await session.expectSuccess("runPython", {"code": "objectName = 'tower'" + readFront}))["result"]

  mesh = stageBlenderServer.session(steps)
  vertices, shared = numpy.array(mesh["vertices"]), []
  for x in (-20, 20):
    boxes = []
    for face in mesh["faces"]:
      corners = vertices[face["vertices"]]
      if (abs(corners[:, 0] - x) < 0.01).all():
        boxes.append((corners[:, 1].min(), corners[:, 1].max(), corners[:, 2].min(), corners[:, 2].max()))
    assert boxes
    shared += [(a, b) for index, a in enumerate(boxes) for b in boxes[index + 1:] if min(a[1], b[1]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[2], b[2]) > 0.5]
  assert shared == []


def testAStoreyOverAGapStandsOnTheRoofTheGapIsOpenOn(stageBlenderServer, tmp_path):
  given = front | {"name": "stack", "path": [[-60, -60], [60, -60]], "facing": "right", "depth": 90, "storeys": [
    {"height": 30, "parapet": 0, "bays": ["wall"] * 6}, {"height": 30, "setBack": 20, "parapet": 0, "bays": ["wall", "wall", {"kind": "gap", "width": 40}, "wall", "wall"]}, {"height": 30, "setBack": 20, "parapet": 0, "bays": ["wall"] * 6}]}

  async def steps(session):
    await frontScene(session, tmp_path)
    built = await session.expectSuccess("buildFrontage", given)
    return built, (await session.expectSuccess("runPython", {"code": "objectName = 'stack'" + readFront}))["result"]

  built, mesh = stageBlenderServer.session(steps)
  corners = numpy.array(mesh["vertices"])
  facing = [face for face in mesh["faces"] if face["normal"][1] < -0.99]
  # The top storey's front lies 40 back of the lowest's, at y = -20: over the gap, 40 wide in the middle, it runs down to the first roof.
  top = [face for face in facing if abs(face["center"][1] + 20) < 0.1]
  assert built["triangles"] > 0 and corners[:, 2].max() > 90
  assert min(face["center"][2] for face in top if abs(face["center"][0]) < 15) < 60
  assert min(face["center"][2] for face in top if abs(face["center"][0]) > 45) > 60


def testFlightsZigzagUpThroughPassages(stageBlenderServer, tmp_path):
  wall = lambda width: {"kind": "wall", "width": width}
  flight = {"kind": "stairs", "width": 18}
  storeys = [
    {"height": 32, "bays": [flight, wall(16), wall(34), wall(20)]}, {"height": 32, "setBack": 21, "bays": ["passage", wall(18), flight, wall(18)]},
    {"height": 32, "setBack": 21, "bays": [wall(38), "passage", wall(16)]}]
  given = front | {"name": "stack", "path": [[-44, -80], [44, -80]], "facing": "right", "depth": 100, "storeys": storeys}
  # Up the first flight, aside onto the landing, out along the terrace, and up the second into the passage over it and out again.
  way = [[-35, -90, 0.5], [-35, -82, 0.5], [-35, -44, 32], [-35, -40, 32.5], [-20, -40, 32.5], [-20, -69, 32.5], [17, -68, 32.5], [17, -61, 32.9], [17, -23, 64.4], [17, -19, 64.9], [5, -19, 64.9], [5, -48, 64.9]]

  async def steps(session):
    await frontScene(session, tmp_path)
    built = await session.expectSuccess("buildFrontage", given)
    walked = await session.expectSuccess("walkRoute", {"path": way})
    narrow = await session.expectError("buildFrontage", given | {"name": "narrow", "storeys": [storeys[0], storeys[1] | {"bays": [{"kind": "passage", "opening": [14, 22]}, wall(18), flight, wall(18)]}]})
    return built, walked, narrow

  built, walked, narrow = stageBlenderServer.session(steps)
  assert walked["verdict"] == "passes" and walked["passingGroups"] == ["small", "medium", "large"]
  # Each passage is lit.
  assert built["lights"] == 2 and "a passage open over 12 of their width" in narrow
