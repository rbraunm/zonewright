from testCliffsAndPlanting import cliff, readMesh, stepScene
from testReach import environment

# In the plateau at 120 a shaft with its floor at -80, between walls no player climbs, and a gorge as deep 300 long.
holes = """
ground = bpy.data.objects["ground"]
for vertex in ground.data.vertices:
  x, y = vertex.co.x, vertex.co.y
  if -55 < x < 55 and 95 < y < 135 or 85 < x < 385 and 95 < y < 175:
    vertex.co.z = -80
ground.data.update()
"""


def testFillsCloseWhatPlayersCannotLeave(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("setZoneProperties", environment | {"safePoint": [0, 85, 120, 0]})
    await session.expectSuccess("runPython", {"code": holes})
    across = {"path": [[0, 180, 120], [0, 85, 120]]}
    before = await session.expectSuccess("walkRoute", across)
    bare = await session.expectError("fillPockets", {"largest": 10000})
    laid = await session.expectSuccess("fillPockets", {"largest": 10000, "material": "rockDark", "crestMaterial": "paving", "seed": 2})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'pocketRock1'" + readMesh}))["result"]
    after = await session.expectSuccess("walkRoute", across)
    again = await session.expectSuccess("fillPockets", {"largest": 10000, "material": "rockDark"})
    await session.expectSuccess("buildCliff", cliff)
    anew = await session.expectSuccess("fillPockets", {"largest": 10000, "anew": True})
    rock = (await session.expectSuccess("runPython", {"code": "objectName = 'pocketRock1'" + readMesh}))["result"]
    return before, bare, laid, mesh, after, again, anew, rock

  before, bare, laid, mesh, after, again, anew, rock = stageBlenderServer.session(steps)
  assert "give material" in bare and before["passingGroups"] == []
  # The shaft, 100 by 30 at its floor and 120 by 50 at its rims, filled from its floor 200 down; the gorge left, to be given a way
  # out, and so the whole floor under the plateau, which the smallest cannot climb back from.
  (fill,), (floor, gorge) = laid["laid"], laid["tooLarge"]
  assert 4800 < fill["area"] < 6100 and 199 < fill["deepest"] < 203 and abs(fill["center"][0]) < 8 and abs(fill["center"][1] - 115) < 8
  assert floor["area"] > 200000 and 20000 < gorge["area"] < 30000 and laid["shutInBefore"]["small"] > 24000
  assert mesh["collections"] == ["terrain"] and laid["triangles"] == len(mesh["faces"]) and all(face["normal"][2] > 0.7 for face in mesh["faces"])
  xs, ys, zs = zip(*mesh["vertices"])
  assert 119 < min(zs) < 120 and 120 < max(zs) < 122.5 and 116 < max(xs) - min(xs) < 124 and 46 < max(ys) - min(ys) < 54
  assert {face["material"] for face in mesh["faces"]} == {"paving"}
  assert after["verdict"] == "passes" and after["passingGroups"] == ["small", "medium", "large"]
  assert again["laid"] == [] and len(again["tooLarge"]) == 2 and again["shutInBefore"]["small"] < laid["shutInBefore"]["small"] - 4000
  # Anew, the one there was is taken away and laid again, now in the rock the cliff near it has at
  # that height.
  assert anew["removed"] == ["pocketRock1"] and len(anew["laid"]) == 1 and {face["material"] for face in rock["faces"]} == {"rock"}
