import math

import numpy

from testCaves import caveCanyon, hall
from testModelsAndDressing import freshScene
from testWalkRoute import instancedStepCode, instancedStepHeight

slope = math.radians(20)


def rampHeight(y, rampY=0.0):
  """The top of a 4-thick cube ramp built at the origin of rampY and turned 20 degrees about X: up toward +y."""
  return 4 / math.cos(slope) + (y - rampY) * math.tan(slope)


def rotationMatrix(rotationDegrees):
  """Blender's XYZ euler: X applied first, then Y, then Z."""
  x, y, z = (math.radians(value) for value in rotationDegrees)
  aboutX = numpy.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
  aboutY = numpy.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
  aboutZ = numpy.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
  return aboutZ @ aboutY @ aboutX


def byName(result):
  return {copy["name"]: copy for copy in result["copies" if "copies" in result else "settled"]}


def testCopiesSinkToTheLowestGroundUnderTheirFootprintAndFollowItWhenItMoves(stageBlenderServer):
  async def steps(session):
    await freshScene(session)
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "ramp", "size": [60, 60, 4], "location": [0, 0, 0], "rotationDegrees": [20, 0, 0]})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "crate", "size": [4, 4, 4], "location": [500, 0, 0]})
    placed = await session.expectSuccess("placeCopies", {"source": "crate", "settle": True, "depth": 0.5, "copies": [
      {"name": "square", "location": [0, 0]}, {"name": "turned", "location": [10, 5], "rotationDegrees": [0, 0, 45]},
    ]})
    await session.expectSuccess("transformObjects", {"names": ["ramp"], "translate": [0, 0, 5]})
    again = await session.expectSuccess("settleObjects", {"names": ["square", "turned"], "depth": 0.5})
    return placed, again

  placed, again = stageBlenderServer.session(steps)
  # A crate's footprint reaches 2 downhill when square and 2*sqrt(2) when turned 45 degrees; its base sinks to the ground there and half a
  # unit more, so its uphill edge is buried and no edge floats.
  for result, rise in ((byName(placed), 0), (byName(again), 5)):
    square, turned = result["square"], result["turned"]
    assert abs(square["location"][2] - (rampHeight(-2) + rise - 0.5)) < 0.005
    assert abs(turned["location"][2] - (rampHeight(5 - 2 * math.sqrt(2)) + rise - 0.5)) < 0.005
    assert square["under"] == [round(rampHeight(-2) + rise, 2), round(rampHeight(2) + rise, 2)]
    assert square["rotationDegrees"] == [0.0, 0.0, 0.0] and turned["rotationDegrees"] == [0.0, 0.0, 45.0]
    assert square["location"][:2] == [0.0, 0.0] and turned["location"][:2] == [10.0, 5.0]


def testSettledCopiesGivenAHeightStandThereAndOnesGivenNoneDropFromAboveTheScene(stageBlenderServer, tmp_path):
  readColumns = r"""
import mathutils
depsgraph = bpy.context.evaluated_depsgraph_get()
down = mathutils.Vector((0, 0, -1))

def heights(fromHeight):
  return [bpy.context.scene.ray_cast(depsgraph, mathutils.Vector((dx, 5 + dy, fromHeight)), down)[1].z for dx in (-2, 0, 2) for dy in (-2, 0, 2)]

result = {'floor': heights(30), 'hill': heights(1000)}
"""

  async def steps(session):
    await caveCanyon(session, tmp_path)
    await session.expectSuccess("cutCave", hall)
    columns = (await session.expectSuccess("runPython", {"code": readColumns}))["result"]
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "post", "size": [4, 4, 16], "location": [150, -120, 0]})
    return columns, await session.expectSuccess("placeCopies", {"source": "post", "settle": True, "copies": [
      {"name": "givenHeight", "location": [0, 5, max(columns["floor"]) + 1]}, {"name": "givenNone", "location": [0, 5]},
    ]})

  columns, placed = stageBlenderServer.session(steps)
  placed = byName(placed)
  # In the hall's tunnel, a post given a height a unit over the floor settles on the floor; one given only [x, y] drops from above the
  # whole scene onto the hill over the tunnel, though at height 0 its middle would stand under the tunnel's ceiling.
  for name, heights in (("givenHeight", columns["floor"]), ("givenNone", columns["hill"])):
    assert numpy.allclose(placed[name]["under"], [min(heights), max(heights)], atol=0.01), (name, placed[name])
    assert abs(placed[name]["spans"][0] - min(heights)) <= 0.01
  assert placed["givenHeight"]["location"][:2] == placed["givenNone"]["location"][:2] == [0.0, 5.0]


def testCopiesRestOnAnObjectAndLieFlushOnARampKeepingTheirHeading(stageBlenderServer):
  async def steps(session):
    await freshScene(session)
    await session.expectSuccess("createTerrainGrid", {"name": "ground", "size": [300, 300], "spacing": 10, "location": [0, 0, 0]})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "table", "size": [20, 10, 6], "location": [60, 80, 0]})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "ramp", "size": [30, 40, 4], "location": [40, -60, 0], "rotationDegrees": [20, 0, 0]})
    await session.expectSuccess("createPrimitive", {"kind": "cube", "name": "crate", "size": [4, 4, 4], "location": [0, 0, -100]})
    await session.expectSuccess("placeCopies", {"source": "crate", "copies": [
      {"name": "onTable", "location": [54, 80, 50], "rotationDegrees": [0, 0, 15]},
      {"name": "big", "location": [60, 81, 50], "rotationDegrees": [0, 0, -10], "scale": 1.3},
      {"name": "overhanging", "location": [69, 80, 50]},
      {"name": "upRamp", "location": [40, -58, 60]},
      {"name": "turnedOnRamp", "location": [36, -64, 60], "rotationDegrees": [0, 0, 30], "scale": 1.5},
    ]})
    table = await session.expectSuccess("settleObjects", {"names": ["onTable", "big", "overhanging"], "onto": "table"})
    ramp = await session.expectSuccess("settleObjects", {"names": ["upRamp", "turnedOnRamp"], "onto": "ramp", "tiltShare": 1})
    rampAgain = await session.expectSuccess("settleObjects", {"names": ["upRamp", "turnedOnRamp"], "onto": "ramp", "tiltShare": 1})
    return table, ramp, rampAgain

  table, ramp, rampAgain = stageBlenderServer.session(steps)
  # The table's top is 6 up; every crate's base rests there, the one hanging half off the edge too, each still turned as placed.
  table = byName(table)
  assert [copy["location"][2] for copy in table.values()] == [6.0, 6.0, 6.0]
  assert [copy["spans"][0] for copy in table.values()] == [6.0, 6.0, 6.0]
  assert [copy["rotationDegrees"] for copy in table.values()] == [[0.0, 0.0, 15.0], [0.0, 0.0, -10.0], [0.0, 0.0, 0.0]]
  # Leaned all the way, each crate stands square to the ramp (turned 20 degrees about X) with its base on the ramp's top, and keeps the
  # turn it had about its own up; settling again changes nothing.
  ramp = byName(ramp)
  for name, turn in (("upRamp", 0), ("turnedOnRamp", 30)):
    x, y, z = ramp[name]["location"]
    assert abs(z - rampHeight(y, -60)) < 0.005
    expected = rotationMatrix([20, 0, 0]) @ rotationMatrix([0, 0, turn])
    assert numpy.abs(rotationMatrix(ramp[name]["rotationDegrees"]) - expected).max() < 1e-3
  assert ramp["upRamp"]["rotationDegrees"] == [20.0, 0.0, 0.0]
  assert byName(rampAgain) == ramp


def testAKitInstanceSettlesOnTheGroundNotOnItself(stageBlenderServer):
  async def steps(session):
    await freshScene(session)
    await session.expectSuccess("createTerrainGrid", {"name": "ground", "size": [400, 400], "spacing": 10, "location": [0, 0, 0]})
    await session.expectSuccess("runPython", {"code": instancedStepCode})
    return await session.expectSuccess("placeCopies", {"source": "stepInstance", "settle": True, "copies": [{"location": [x, -100]} for x in (-100, 0, 100)]})

  placed = stageBlenderServer.session(steps)
  # Each copy of the kit's step, taller than a player's step, stands on the flat ground, not on its own step or the one it was copied from.
  assert [copy["location"][2] for copy in placed["copies"]] == [0.0, 0.0, 0.0]
  assert [copy["spans"] for copy in placed["copies"]] == [[0.0, instancedStepHeight]] * 3
