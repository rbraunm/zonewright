import math

from conftest import writePNG
from testModelsAndDressing import freshScene

# A floor at 0 south of y = 40 and a plateau at 120 north of y = 70, the wall between them.
stepGround = """
ground = bpy.data.objects["ground"]
for vertex in ground.data.vertices:
  vertex.co.z = 120 * min(max((vertex.co.y - 40) / 30, 0), 1)
ground.data.update()
"""
readMesh = """
owner = bpy.data.objects[objectName]
result = {
  "vertices": [list(owner.matrix_world @ vertex.co) for vertex in owner.data.vertices],
  "faces": [{"normal": list(face.normal), "area": face.area, "center": list(owner.matrix_world @ face.center), "material": owner.material_slots[face.material_index].material.name} for face in owner.data.polygons],
  "collections": [collection.name for collection in owner.users_collection],
}
"""
readShade = "import bridgeCaveLight\nshares = bridgeCaveLight.sceneLightShares(bpy.data.objects[objectName])\nresult = None if shares is None else [[list(v.co), float(s)] for v, s in zip(bpy.data.objects[objectName].data.vertices, shares)]"


async def stepScene(session, tmp_path):
  await freshScene(session)
  await session.expectSuccess("createTerrainGrid", {"name": "ground", "size": [800, 400], "spacing": 10, "location": [0, 0, 0], "collection": "terrain"})
  await session.expectSuccess("runPython", {"code": stepGround})
  for name, color in (("rock", (180, 90, 50, 255)), ("rockDark", (90, 50, 30, 255)), ("paving", (120, 120, 120, 255))):
    writePNG(tmp_path / f"{name}.png", 8, 8, color)
    await session.expectSuccess("createMaterial", {"name": name, "diffuseTexture": str(tmp_path / f"{name}.png")})
  await session.expectSuccess("assignMaterial", {"objectName": "ground", "materialName": "rock"})


cliff = {"name": "cliff", "path": {"level": 20, "from": [-300, 30], "to": [300, 30]}, "bottom": 0, "top": 120, "material": "rockDark", "bands": [{"from": 60, "material": "rock"}], "seed": 4}


def testCliffStandsAgainstTheWallItTraces(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    built = await session.expectSuccess("buildCliff", cliff)
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readMesh}))["result"]
    again = await session.expectSuccess("buildCliff", {"name": "cliff", "shape": {"column": {"out": 5}}})
    bare = await session.expectError("buildCliff", {"name": "unbuilt", "top": 90})
    kept = await session.expectSuccess("getRockAndPlanting", {})
    wrongShape = await session.expectError("buildCliff", cliff | {"shape": {"columns": {"out": 5}}})
    noWall = await session.expectError("buildCliff", cliff | {"name": "lost", "path": {"level": 300, "from": [-300, 30], "to": [300, 30]}})
    taken = await session.expectError("buildCliff", cliff | {"name": "ground"})
    return built, mesh, again, bare, kept, wrongShape, noWall, taken

  built, mesh, again, bare, kept, wrongShape, noWall, taken = stageBlenderServer.session(steps)
  assert mesh["collections"] == ["terrain"] and built["rebuilt"] is False and built["triangles"] == len(mesh["faces"])
  # The wall rises toward +y, so the face stands before it at lower y and looks to -y; what looks sideways out of a crack or down a
  # pinnacle's flank is not turned into the rock.
  front = [face for face in mesh["faces"] if abs(face["normal"][2]) < 0.5]
  inward = sum(face["area"] for face in front if face["normal"][1] > 0.5)
  assert inward < 0.02 * sum(face["area"] for face in front), inward / sum(face["area"] for face in front)
  middle = [vertex for vertex in mesh["vertices"] if abs(vertex[0]) < 200]
  assert max(z for _, _, z in middle) <= 120 and min(z for _, _, z in middle) < 0
  assert min(y for _, y, _ in middle) < 20
  # The bands change the rock at a bed, so level all along.
  assert {face["material"] for face in mesh["faces"]} == {"rock", "rockDark"}
  assert min(face["center"][2] for face in mesh["faces"] if face["material"] == "rock") > max(-10, 60 - 95)
  assert again["rebuilt"] is True and again["length"] == built["length"] and "needs its bottom, material, path" in bare
  assert [entry["name"] for entry in kept["cliffs"]] == ["cliff"] and kept["cliffs"][0]["shape"]["column"] == {"width": [24, 66], "out": 5, "edge": 0.2}
  assert "not 'columns'" in wrongShape and "nowhere rises past 300" in noWall and "another kind" in taken


def testCliffLeavesAGradedWayOpen(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("addShapingPass", {"objectName": "ground", "name": "forms"})
    await session.expectSuccess("gradeRoute", {"objectName": "ground", "name": "way", "points": [[0, -190, 0], [0, 190, 120]], "width": 24, "maximumGradeDegrees": 30})
    built = await session.expectSuccess("buildCliff", cliff)
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readMesh}))["result"]
    return built, mesh

  built, mesh = stageBlenderServer.session(steps)
  assert built["openedForWays"] > 0
  # Nothing of it stands on the way, which climbs from 0 at y -190 to 120 at y 190; what lies under the way is in the ground.
  assert not [face for face in mesh["faces"] if abs(face["center"][0]) < 12 and face["center"][2] > (face["center"][1] + 190) / 380 * 120]


def testBakedShadeDarkensWhatTheSkyDoesNotReach(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    before = (await session.expectSuccess("runPython", {"code": "objectName = 'ground'\n" + readShade}))["result"]
    baked = await session.expectSuccess("bakeShade", {"strength": 1, "reach": 200, "rays": 32, "floor": 0})
    shares = (await session.expectSuccess("runPython", {"code": "objectName = 'ground'\n" + readShade}))["result"]
    await session.expectSuccess("bakeShade", {"strength": 0})
    after = (await session.expectSuccess("runPython", {"code": "objectName = 'ground'\n" + readShade}))["result"]
    refused = await session.expectError("bakeShade", {"strength": 1.5})
    return before, baked, shares, after, refused

  before, baked, shares, after, refused = stageBlenderServer.session(steps)
  assert before is None and after is None and "from 0 to 1" in refused
  assert baked["meshes"] == 1 and [entry["object"] for entry in baked["darkest"]] == ["ground"]
  at = lambda x, y: next(share for (vx, vy, _), share in shares if abs(vx - x) < 1e-3 and abs(vy - y) < 1e-3)
  # The open floor far from the wall and the plateau see the whole sky; the wall's foot loses what the wall hides.
  assert at(0, -190) > 0.99 and at(0, 190) > 0.99 and at(0, 40) < 0.9 and at(0, 40) < at(0, -20) < at(0, -120)


def testPlantingKeepsToWhereEachKindGrows(stageBlenderServer, tmp_path):
  region = {"bottom": -20, "top": 200, "intent": "a valley", "access": "play"}
  plant = {"name": "growth", "regions": ["floor"], "seed": 3, "notOn": ["paving"], "palette": [
    {"source": "bush", "per10k": 4, "scale": [0.5, 1.5], "favors": "wallFoot", "within": 30, "clump": [1, 3], "spread": 20},
    {"source": "tuft", "per10k": 6, "slope": [0, 20]},
  ]}
  places = "result = sorted([round(v, 3) for v in owner.location] + [owner.data.name] for owner in bpy.data.collections['growth'].objects)"

  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("createRegion", region | {"name": "floor", "outline": [[-380, -180], [380, -180], [380, 180], [-380, 180]]})
    await session.expectSuccess("addSurfaceLayer", {"objectName": "ground", "name": "paved"})
    await session.expectSuccess("paintSurface", {"objectName": "ground", "layer": "paved", "material": "paving", "selector": {"box": {"minimum": [100, -200, -10], "maximum": [400, 200, 200]}}})
    for name in ("bush", "tuft"):
      await session.expectSuccess("createPrimitive", {"kind": "cube", "name": name, "size": [4, 4, 6], "location": [0, 0, 500], "collection": "sources"})
    first = await session.expectSuccess("plantRegions", plant)
    firstPlaces = (await session.expectSuccess("runPython", {"code": places}))["result"]
    second = await session.expectSuccess("plantRegions", {"name": "growth"})
    secondPlaces = (await session.expectSuccess("runPython", {"code": places}))["result"]
    unplanted = await session.expectError("plantRegions", {"name": "nothingYet", "seed": 2})
    unknown = await session.expectError("plantRegions", plant | {"regions": ["nowhere"]})
    badEntry = await session.expectError("plantRegions", plant | {"palette": [{"source": "bush", "density": 4}]})
    return first, firstPlaces, second, secondPlaces, unplanted, unknown, badEntry

  first, firstPlaces, second, secondPlaces, unplanted, unknown, badEntry = stageBlenderServer.session(steps)
  assert first["replaced"] is False and second["replaced"] is True and firstPlaces == secondPlaces
  assert {entry["source"]: entry["placed"] > 0 for entry in first["bySource"]} == {"bush": True, "tuft": True} and first["placed"] == len(firstPlaces)
  bushes = [place for place in firstPlaces if place[3].startswith("bush")]
  # The wall stands from y 40 to 70 and a bush grows within 1.8 times 30 of it, its clump up to 20 farther.
  assert [place for place in bushes if not 40 - 1.8 * 30 - 20 - 10 < place[1] < 70] == []
  # Nothing on the paving (its faces start at x 100), and tufts only on the level.
  assert all(x <= 101 for x, *_ in firstPlaces)
  assert all(math.isclose(z, 0, abs_tol=4) or math.isclose(z, 120, abs_tol=4) for _, _, z, name in firstPlaces if name.startswith("tuft"))
  assert "needs its regions and palette" in unplanted and "unknown: ['nowhere']" in unknown and "takes" in badEntry


def testButteStandsFreeWithItsRockOutwardAndItsTopClosed(stageBlenderServer, tmp_path):
  outline = [[-120, -120], [-40, -150], [30, -110], [20, -50], [-90, -40]]

  async def steps(session):
    await stepScene(session, tmp_path)
    built = await session.expectSuccess("buildCliff", cliff | {"name": "butte", "path": {"outline": outline}, "top": 150})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'butte'" + readMesh}))["result"]
    edges = (await session.expectSuccess("runPython", {"code": (
      "import collections\nowner = bpy.data.objects['butte']\ncount = collections.Counter()\n"
      "spot = lambda index: tuple(round(value, 2) for value in owner.data.vertices[index].co)\n"
      "for face in owner.data.polygons:\n  corners = [spot(index) for index in face.vertices]\n"
      "  for a, b in zip(corners, corners[1:] + corners[:1]):\n    count[frozenset((a, b))] += 1\n"
      "result = [sorted(edge) for edge, uses in count.items() if len(edge) == 2 and uses == 1]"
    )}))["result"]
    short = await session.expectError("buildCliff", cliff | {"name": "line", "path": {"outline": outline[:2]}})
    return built, mesh, edges, short

  built, mesh, edges, short = stageBlenderServer.session(steps)
  middle = [sum(point[axis] for point in outline) / len(outline) for axis in (0, 1)]
  sides = [face for face in mesh["faces"] if abs(face["normal"][2]) < 0.3]
  outward = [sum((face["center"][axis] - middle[axis]) * face["normal"][axis] for axis in (0, 1)) > 0 for face in sides]
  assert built["side"] is None and sum(outward) > 0.85 * len(outward)
  # Only its foot, sunk in the ground, is open: every other edge joins two faces, the one line where the loop closes among them.
  assert edges and all(point[2] < 0 for edge in edges for point in edge)
  assert 150 - 1.7 * 42 < max(z for _, _, z in mesh["vertices"]) <= 152
  assert "at least three" in short


def testPlantingKeepsATreesBranchesOffAWay(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("createRegion", {"name": "floor", "outline": [[-380, -180], [380, -180], [380, 20], [-380, 20]], "bottom": -20, "top": 200, "intent": "a road", "access": "play"})
    await session.expectSuccess("addShapingPass", {"objectName": "ground", "name": "forms"})
    await session.expectSuccess("gradeRoute", {"objectName": "ground", "name": "road", "points": [[-390, -80, 0], [390, -80, 0]], "width": 20})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "tree", "size": [40, 40, 30], "location": [0, 0, 500], "collection": "sources"})
    await session.expectSuccess("plantRegions", {"name": "grove", "regions": ["floor"], "palette": [{"source": "tree", "per10k": 6, "scale": [1, 1], "apart": 0.2}]})
    return (await session.expectSuccess("runPython", {"code": "result = [owner.location.y for owner in bpy.data.collections['grove'].objects]"}))["result"]

  planted = stageBlenderServer.session(steps)
  # The road is 10 to each side of y -80, with 4 beside it and 16 for a tree 40 wide.
  assert len(planted) > 15 and min(abs(y + 80) for y in planted) >= 30


def testCliffComesDownAtItsEndsAndLeavesAStretchWithoutAFloor(stageBlenderServer, tmp_path):
  # A pit 200 deep in the floor before the wall, from x 60 to 140.
  pit = """
ground = bpy.data.objects["ground"]
for vertex in ground.data.vertices:
  if 60 <= vertex.co.x <= 140 and vertex.co.y <= 40:
    vertex.co.z = -200
ground.data.update()
"""

  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("runPython", {"code": pit})
    built = await session.expectSuccess("buildCliff", cliff | {"path": [[-300, 25], [300, 25]], "side": "left"})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readMesh}))["result"]
    floorless = await session.expectError("buildCliff", cliff | {"name": "floating", "path": [[70, 25], [135, 25]], "side": "left"})
    return built, mesh, floorless

  built, mesh, floorless = stageBlenderServer.session(steps)
  assert "Nothing of the cliff is left" in floorless
  highest = lambda low, high: max((z for x, _, z in mesh["vertices"] if low < x < high), default=None)
  assert built["openedForWays"] > 0 and not [face for face in mesh["faces"] if 70 < face["center"][0] < 130]
  assert highest(-200, -50) > 80 and highest(-300, -288) < 60 and min(z for _, _, z in mesh["vertices"]) > -180


def testFurnishedWayStandsOffItsEdgesAndOffThePlots(stageBlenderServer, tmp_path):
  lamp = {
    "name": "lamps", "way": {"path": [[-300, -100, 0], [300, -100, 0]], "width": 20}, "source": "post", "spacing": 100, "side": "both", "offset": 3,
    "light": {"height": 10, "color": [1, 0.6, 0.3], "radius": 60}, "emitter": {"height": 11, "definition": 106},
  }
  readSet = """
members = bpy.data.collections["lamps"].objects
result = {kind: sorted([round(value, 2) for value in member.location] for member in members if member.type == kind) for kind in ("MESH", "LIGHT", "EMPTY")}
"""

  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("createPrimitive", {"kind": "cylinder", "name": "post", "size": [2, 2, 12], "location": [0, 0, 500], "segments": 8})
    await session.expectSuccess("setZoneHousing", {"role": "featured", "intent": "a street", "placement": "world", "plotBudget": {"player": 2, "guild": 0}})
    await session.expectSuccess("placePlot", {"address": "1 Street", "kind": "player", "center": [0, -150], "facingDegrees": 0, "size": [80, 80]})
    first = await session.expectSuccess("furnishWay", lamp)
    standing = (await session.expectSuccess("runPython", {"code": readSet}))["result"]
    again = await session.expectSuccess("furnishWay", lamp | {"side": "left", "light": None, "emitter": None})
    after = (await session.expectSuccess("runPython", {"code": readSet}))["result"]
    noRoute = await session.expectError("furnishWay", lamp | {"way": "Main Street"})
    return first, standing, again, after, noRoute

  first, standing, again, after, noRoute = stageBlenderServer.session(steps)
  # Seven stations 100 apart, one each side at 13 from the middle line; the plot's yard takes the ones whose foot is in it.
  assert first["placed"] + first["skipped"] == 14 and first["lights"] == first["flames"] == first["placed"]
  assert {y for _, y, _ in standing["MESH"]} == {-113.0, -87.0} and all(z == 0 for *_, z in standing["MESH"])
  assert not [place for place in standing["MESH"] if abs(place[0]) <= 40 and place[1] <= -110]
  assert standing["LIGHT"] == [[x, y, 10.0] for x, y, _ in standing["MESH"]] and standing["EMPTY"] == [[x, y, 11.0] for x, y, _ in standing["MESH"]]
  assert again["replaced"] is True and again["placed"] == 7 and after["LIGHT"] == [] and {y for _, y, _ in after["MESH"]} == {-87.0}
  assert "No graded route 'Main Street'" in noRoute


def testCliffStandsOnASlopeWhoseLineLiesOverItsBottom(stageBlenderServer, tmp_path):
  # A long bank, 200 up over 160, whose foot line is traced 90 over the bottom the cliff is given.
  bank = """
ground = bpy.data.objects["ground"]
for vertex in ground.data.vertices:
  vertex.co.z = 200 * min(max((vertex.co.y + 60) / 160, 0), 1)
ground.data.update()
"""

  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("runPython", {"code": bank})
    built = await session.expectSuccess("buildCliff", cliff | {"path": {"level": 90, "from": [-300, 10], "to": [300, 10]}, "top": 200})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readMesh}))["result"]
    return built, mesh

  built, mesh = stageBlenderServer.session(steps)
  middle = [vertex for vertex in mesh["vertices"] if abs(vertex[0]) < 200]
  assert built["openedForWays"] == 0 and max(z for _, _, z in middle) > 120
  # It steps back with the bank: its top stands well behind its foot, never a sheer face hung out over the slope.
  tops, feet = ([y for _, y, z in middle if z > 120], [y for _, y, z in middle if z < 60])
  assert min(tops) > min(feet) + 15
