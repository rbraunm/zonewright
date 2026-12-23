from testCliffsAndPlanting import readMesh, stepScene

# A shaft in the plateau at 120, its floor at -80 between walls no player climbs, and a notch in the plateau's edge open to the floor before it.
holes = """
ground = bpy.data.objects["ground"]
for vertex in ground.data.vertices:
  x, y = vertex.co.x, vertex.co.y
  if -55 < x < 55 and 95 < y < 135:
    vertex.co.z = -80
  elif 195 < x < 245 and 45 < y < 105:
    vertex.co.z = 20
ground.data.update()
"""
shaft = {"name": "shaftFill", "inside": [0, 115], "lips": [[0, 145, 120]], "material": "rockDark", "crestMaterial": "paving", "seed": 2}


def testALidOfRockClosesAShaftAtItsLips(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("runPython", {"code": holes})
    across = {"path": [[0, 180, 120], [0, 85, 120]]}
    before = await session.expectSuccess("walkRoute", across)
    laid = await session.expectSuccess("fillPocket", shaft)
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'shaftFill'" + readMesh}))["result"]
    after = await session.expectSuccess("walkRoute", across)
    kept = await session.expectSuccess("getRockAndPlanting", {})
    again = await session.expectSuccess("fillPocket", {"name": "shaftFill", "lips": [[0, 145, 100]]})
    return before, laid, mesh, after, kept, again

  before, laid, mesh, after, kept, again = stageBlenderServer.session(steps)
  assert mesh["collections"] == ["terrain"] and laid["rebuilt"] is False and laid["triangles"] == len(mesh["faces"])
  # The floor lies 200 under the lips, and the lid half a unit; its roughness is less than the smallest step.
  assert 199 < laid["deepest"] < 200 and 119.4 < laid["heights"][0] < laid["heights"][1] < 122
  assert {face["material"] for face in mesh["faces"]} == {"paving"} and all(face["normal"][2] > 0.7 for face in mesh["faces"])
  # The shaft is 100 by 30 at its floor and 120 by 50 at its lips, and the lid runs a unit into the rock.
  xs, ys, _ = zip(*mesh["vertices"])
  assert 118 < max(xs) - min(xs) < 124 and 48 < max(ys) - min(ys) < 54
  assert before["passingGroups"] == []
  assert after["verdict"] == "passes" and after["passingGroups"] == ["small", "medium", "large"]
  assert [pocket["name"] for pocket in kept["pockets"]] == ["shaftFill"]
  assert again["rebuilt"] is True and 99 < again["heights"][0] < again["heights"][1] < 102


def testAFillIsRefusedWhereTheHoleIsOpenOrHoldsAPlot(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("runPython", {"code": holes})
    opened = await session.expectError("fillPocket", shaft | {"name": "notch", "inside": [220, 80], "lips": [[220, 115, 120]]})
    await session.expectSuccess("setZoneHousing", {"role": "featured", "intent": "a lot in a shaft", "placement": "world", "plotBudget": {"player": 1, "guild": 0}})
    await session.expectSuccess("placePlot", {"address": "1 Shaft", "center": [0, 115], "facingDegrees": 180, "size": [40, 20]})
    held = await session.expectError("fillPocket", shaft)
    bare = await session.expectError("fillPocket", {"name": "bare", "inside": [0, 115]})
    return opened, held, bare

  opened, held, bare = stageBlenderServer.session(steps)
  assert "runs on past 160" in opened and "lies in the hole" in held and "needs its lips, material" in bare
