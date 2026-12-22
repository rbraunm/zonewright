from testModelsAndDressing import freshScene

# Copies of one mesh turned, scaled and one of them sheared by its parent, over a floor.
layOut = """
import random
generator = random.Random(4)
source = bpy.data.objects["stone"]
for index in range(400):
  copy = source.copy()
  copy.location = (generator.uniform(-190, 190), generator.uniform(-190, 190), generator.uniform(0, 30))
  copy.rotation_euler = [generator.uniform(0, 6.3) for _ in range(3)]
  copy.scale = [generator.uniform(0.3, 4)] * 3 if index % 3 else [generator.uniform(0.3, 4) for _ in range(3)]
  bpy.context.scene.collection.objects.link(copy)
parent = bpy.data.objects.new("parent", None)
parent.scale = (1, 5, 1)
bpy.context.scene.collection.objects.link(parent)
source.parent, source.rotation_euler = parent, (0.4, 0.3, 0.8)
bpy.context.view_layer.update()
"""
castBothWays = """
import random, bridgeMeshAccess, numpy
surfaces = bridgeMeshAccess.PlayerSurfaces()
everything = bridgeMeshAccess.PlayerSurfaces()
everything.radii = numpy.full(len(everything.radii), 1e9)
generator, differing, hits = random.Random(9), [], 0
for index in range(3000):
  origin = mathutils.Vector((generator.uniform(-200, 200), generator.uniform(-200, 200), generator.uniform(1, 60)))
  direction = mathutils.Vector([generator.uniform(-1, 1) for _ in range(3)])
  distance = generator.choice([5, 60, 1e5])
  found, sought = surfaces.castOn(origin, direction, distance), everything.castOn(origin, direction, distance)
  hits += found is not None
  if (found is None) != (sought is None) or found is not None and (found[2] != sought[2] or (found[0] - sought[0]).length > 1e-6):
    differing.append(index)
result = {"differing": differing, "hits": hits, "members": len(surfaces.members), "trees": len({id(member.tree) for member in surfaces.members})}
"""


def testCastsFindWhatTheyWouldWithoutTheSpheresAndCopiesShareATree(stageBlenderServer):
  async def steps(session):
    await freshScene(session)
    await session.expectSuccess("createTerrainGrid", {"name": "ground", "size": [400, 400], "spacing": 20, "location": [0, 0, 0]})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "stone", "size": [6, 3, 8], "location": [0, 0, 5]})
    await session.expectSuccess("runPython", {"code": layOut})
    return (await session.expectSuccess("runPython", {"code": castBothWays}))["result"]

  found = stageBlenderServer.session(steps)
  assert found["differing"] == [] and found["hits"] > 1000
  assert found["members"] == 402 and found["trees"] == 2
