from testCliffsAndPlanting import cliff, readMesh, stepScene

housing = {"role": "featured", "intent": "a lot by a wall", "placement": "world", "plotBudget": {"player": 1, "guild": 0}}


def testLedgesLieAtACliffsFootOnItsOpenSide(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    await session.expectSuccess("setZoneHousing", housing)
    await session.expectSuccess("placePlot", {"address": "1 Foot", "center": [150, -10], "facingDegrees": 180, "size": [120, 60]})
    await session.expectSuccess("buildCliff", cliff)
    laid = await session.expectSuccess("buildLedges", {"name": "talus", "path": "cliff", "material": "rockDark", "bands": [{"material": "rock"}], "crestMaterial": "paving", "spacing": [20, 40], "seed": 3})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'talus'" + readMesh}))["result"]
    rock = (await session.expectSuccess("runPython", {"code": "objectName = 'cliff'" + readMesh}))["result"]
    again = await session.expectSuccess("buildLedges", {"name": "talus", "blocks": [0, 0]})
    return laid, mesh, rock, again

  laid, mesh, rock, again = stageBlenderServer.session(steps)
  assert laid["rebuilt"] is False and laid["triangles"] == len(mesh["faces"]) and mesh["collections"] == ["terrain"]
  # The wall rises to +y: they lie before its face, on the floor at 0, none on the plateau, rooted in the ground.
  foot = min(y for x, y, z in rock["vertices"] if z < 10)
  assert max(y for _, y, _ in mesh["vertices"]) < 55 and min(y for _, y, _ in mesh["vertices"]) < foot
  assert min(z for *_, z in mesh["vertices"]) < -2 and 3 < max(z for *_, z in mesh["vertices"]) < 20
  # Nothing on the lot, which some would have taken.
  assert laid["refused"].get("a plot") and not [vertex for vertex in mesh["vertices"] if 92 < vertex[0] < 208 and -38 < vertex[1] < 18]
  # Faces look out: every slab's open top looks up in the crest's material, its sides in the rock's.
  tops = [face for face in mesh["faces"] if face["material"] == "paving"]
  assert tops and all(face["normal"][2] > 0.9 for face in tops)
  assert {face["material"] for face in mesh["faces"] if face["normal"][2] < 0.5} == {"rockDark", "rock"}
  assert again["rebuilt"] is True and again["ledges"] < laid["ledges"]


def testLedgesStandAtChosenSpotsOrAreRefused(stageBlenderServer, tmp_path):
  async def steps(session):
    await stepScene(session, tmp_path)
    placed = await session.expectSuccess("buildLedges", {"name": "rim", "material": "rock", "spots": [[-100, 140, 40, 12, 90], [0, 55, 40, 12, 0]]})
    mesh = (await session.expectSuccess("runPython", {"code": "objectName = 'rim'" + readMesh}))["result"]
    both = await session.expectError("buildLedges", {"name": "both", "material": "rock", "path": "cliff", "spots": [[0, 0, 10, 4, 0]]})
    bare = await session.expectError("buildLedges", {"name": "bare", "spots": [[0, 0, 10, 4, 0]]})
    nowhere = await session.expectError("buildLedges", {"name": "steep", "material": "rock", "spots": [[0, 55, 40, 12, 0]]})
    return placed, mesh, both, bare, nowhere

  placed, mesh, both, bare, nowhere = stageBlenderServer.session(steps)
  assert placed["ledges"] == 1 and placed["refused"] == {"too steep": 1}
  xs, ys, zs = zip(*mesh["vertices"])
  # On the plateau at 120, 12 over it, longer the way it was turned.
  assert 131 < max(zs) < 134 and max(ys) - min(ys) > max(xs) - min(xs) and abs(sum(xs) / len(xs) + 100) < 8
  assert "one of them" in both and "need their material" in bare and "too steep" in nowhere
