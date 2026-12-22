"""Arranging copies as an artist sets props: many linked copies in one call, each with its own place, rotation, and scale (what an EQ
placement holds); sets generated along rows, grids, rings, and routes, returned copy by copy so they can be edited; and settling onto the
ground by footprint from above the whole scene, or onto another object. Runs under Blender's Python."""
import functools
import math

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeKitData
import bridgeMeshAccess
import bridgeObjects
import bridgeStructureData

copyKeys = {"name", "location", "rotationDegrees", "scale"}
facings = ("out", "in", "along")
settleLift = 10.0
# Settling turns a copy at most this many times to find where its tilted footprint rests.
settleRounds = 3


def requireCopy(index, copy, settle):
  if not isinstance(copy, dict) or not copyKeys >= set(copy) or "location" not in copy:
    raise ValueError(f"Copy {index} is {{location, rotationDegrees, scale, name}} with a location, got {copy!r}")
  location = copy["location"]
  if len(location) not in ((2, 3) if settle else (3,)):
    raise ValueError(f"Copy {index}: location is [x, y, z]" + (" or [x, y] when settled" if settle else "") + f", got {location!r}")
  rotation = copy.get("rotationDegrees", [0, 0, 0])
  if len(rotation) != 3:
    raise ValueError(f"Copy {index}: rotationDegrees is [x, y, z], got {rotation!r}")
  scale = copy.get("scale", 1.0)
  if not isinstance(scale, (int, float)) or scale <= 0:
    raise ValueError(f"Copy {index}: scale is one positive number (a placement takes one uniform scale), got {scale!r}")
  return {
    "name": copy.get("name"), "location": [float(value) for value in location] + ([0.0] if len(location) == 2 else []), "fromAbove": len(location) == 2,
    "rotationDegrees": [float(value) for value in rotation], "scale": float(scale),
  }


def describeCopy(sceneObject):
  return {
    "name": sceneObject.name, "location": bridgeObjects.roundVector(sceneObject.location),
    "rotationDegrees": bridgeObjects.roundVector([math.degrees(angle) for angle in sceneObject.rotation_euler], 2), "scale": round(sceneObject.scale[0], 4),
  }


def placeCopies(source, copies, collection, settle, depth, tiltShare):
  """Linked copies of an object (sharing its mesh), each placed, turned, tilted, and scaled as given; settled onto the ground by footprint
  when asked, from where each stands, or from above the whole scene for one given [x, y]."""
  sourceObject = bridgeMeshAccess.requireObject(source)
  bridgeStructureData.requireNotStructurePart(sourceObject, "placeCopies")
  if not copies:
    raise ValueError("placeCopies needs at least one copy")
  specs = [requireCopy(index, copy, settle) for index, copy in enumerate(copies)]
  for index, spec in enumerate(specs):
    if spec["name"] is not None:
      bridgeObjects.requireNewName(spec["name"])
    if bridgeKitData.isPlacedPiece(sourceObject) and (spec["scale"] != 1.0 or spec["rotationDegrees"][0] != 0.0 or spec["rotationDegrees"][1] != 0.0):
      raise ValueError(f"Copy {index} of placed kit piece '{source}' is tilted or scaled; a placed piece stands upright at scale 1, turned only about the vertical (rotationDegrees [0, 0, turn])")
  destinations = [bridgeObjects.targetCollection(collection)] if collection is not None else list(sourceObject.users_collection)
  placed = []
  for spec in specs:
    copy = sourceObject.copy()
    if spec["name"] is not None:
      copy.name = spec["name"]
    copy.location = spec["location"]
    copy.rotation_mode = "XYZ"
    copy.rotation_euler = [math.radians(value) for value in spec["rotationDegrees"]]
    copy.scale = [spec["scale"]] * 3
    for destination in destinations:
      destination.objects.link(copy)
    placed.append(copy)
  bpy.context.view_layer.update()
  if not settle:
    return {"source": source, "copies": [describeCopy(copy) for copy in placed]}
  fromAbove = {copy.name for copy, spec in zip(placed, specs) if spec["fromAbove"]}
  return {"source": source, "copies": settleObjects([copy.name for copy in placed], depth, tiltShare, None, fromAbove)["settled"]}


def surfacesExcept(names, onto):
  """A BVH over what objects settle on: one named object, whole, or what players stand on apart from the objects being settled."""
  if onto is not None:
    positions, triangles = bridgeMeshAccess.partTriangles(bridgeMeshAccess.objectParts(bridgeMeshAccess.requireObject(onto)))
  else:
    positions, triangles = bridgeMeshAccess.selectedTriangles(bridgeMeshAccess.playerSolidObjects(names), bridgeMeshAccess.solidFaces)
  if len(triangles) == 0:
    raise ValueError("Nothing to settle onto")
  return mathutils.bvhtree.BVHTree.FromPolygons(positions.tolist(), triangles.tolist())


def footprint(sceneObject):
  """The object's evaluated bounding box in world space: its bottom and top heights and plan samples (corners, edge middles, and
  middle)."""
  depsgraph = bpy.context.evaluated_depsgraph_get()
  corners = numpy.array([list(corner) for corner in bridgeMeshAccess.worldBoundsCorners(sceneObject, depsgraph)])
  low, high = corners[:, :2].min(axis=0), corners[:, :2].max(axis=0)
  samples = [[x, y] for x in (low[0], (low[0] + high[0]) / 2, high[0]) for y in (low[1], (low[1] + high[1]) / 2, high[1])]
  return float(corners[:, 2].min()), float(corners[:, 2].max()), samples


def heading(sceneObject):
  """The turn about the vertical left once the object's lean is taken off (a swing-twist split), so settling again keeps it exactly."""
  rotation = sceneObject.rotation_euler.to_quaternion()
  swing = mathutils.Vector((0.0, 0.0, 1.0)).rotation_difference(rotation @ mathutils.Vector((0.0, 0.0, 1.0)))
  return (swing.inverted() @ rotation).to_euler("XYZ").z


def restingLift(sceneObject, surfaces, castHeight):
  """How far to raise the object so none of its vertices lies below the surface under it: where it rests on that surface."""
  positions, _ = bridgeMeshAccess.partTriangles(bridgeMeshAccess.objectParts(sceneObject))
  down = mathutils.Vector((0.0, 0.0, -1.0))
  gaps = []
  for x, y, z in positions:
    location = surfaces.ray_cast(mathutils.Vector((x, y, castHeight)), down, castHeight + bridgeMeshAccess.waterReach)[0]
    if location is not None:
      gaps.append(location.z - z)
  return max(gaps) if gaps else None


def castWithNormal(surfaces, origin, direction, distance):
  location, normal, _, _ = surfaces.ray_cast(origin, direction, distance)
  return None if location is None else (location, normal)


def dropHeight(sceneObject, surfaces, castHeight):
  """Where an object drops from where rock lies over ground at its middle (in a cave, under an overhang or a roof), looked for from
  halfway up it: the first face over it, either way it faces (a one-sided roof, or terrain folding over a cave's mouth, is met from
  behind), but not one met from behind where most level ways out meet faces from behind too, as from inside a solid raised through it.
  From its own top, or from just under the rock where its top reaches it (a column under a hall's ceiling), so it lands on the ground
  under that rock; else from above the whole scene (an object sunk into a solid rises onto its top)."""
  bottom, top, samples = footprint(sceneObject)
  middle = numpy.mean(samples, axis=0)
  origin = mathutils.Vector((middle[0], middle[1], (bottom + top) / 2))
  location, normal, _, _ = surfaces.ray_cast(origin, mathutils.Vector((0.0, 0.0, 1.0)), castHeight)
  if location is None or normal.z >= 0 and bridgeMeshAccess.enclosedAround(functools.partial(castWithNormal, surfaces), origin):
    return castHeight
  underRock = location.z - bridgeMeshAccess.castNudge
  ground, groundNormal, _, _ = surfaces.ray_cast(mathutils.Vector((middle[0], middle[1], underRock)), mathutils.Vector((0.0, 0.0, -1.0)))
  return min(top, underRock) if ground is not None and groundNormal.z > 0 else castHeight


def settleObjects(names, depth, tiltShare, onto, fromAbove=()):
  """Drop each object by its footprint, from above the whole scene, or from where it is when rock lies over it (dropHeight; never for
  those named in fromAbove): onto the ground, sunk to the lowest ground under its footprint so no edge floats; or onto a named object,
  resting on it with no vertex below its surface; then `depth` lower. tiltShare (0 to 1) turns it that share of the way toward the
  slope under it, keeping its heading."""
  if not 0 <= tiltShare <= 1:
    raise ValueError(f"tiltShare is 0 to 1, got {tiltShare}")
  objects = [bridgeMeshAccess.requireObject(name) for name in names]
  for sceneObject in objects:
    bridgeStructureData.requireNotStructurePart(sceneObject, "settleObjects")
    if tiltShare > 0 and bridgeKitData.isPlacedPiece(sceneObject):
      raise ValueError(f"'{sceneObject.name}' is a placed kit piece, which stands upright and turns only about the vertical so its sockets meet; settle it with tiltShare 0")
  surfaces = surfacesExcept(set(names), onto)
  castHeight = bridgeMeshAccess.sceneTopHeight() + settleLift
  down = mathutils.Vector((0.0, 0.0, -1.0))
  settled, missed = [], []
  for sceneObject in objects:
    bpy.context.view_layer.update()
    dropFrom = castHeight if sceneObject.name in fromAbove else dropHeight(sceneObject, surfaces, castHeight)
    for _ in range(settleRounds if tiltShare > 0 else 1):
      bpy.context.view_layer.update()
      _, _, samples = footprint(sceneObject)
      hits = [surfaces.ray_cast(mathutils.Vector((x, y, dropFrom)), down, dropFrom + bridgeMeshAccess.waterReach)[0] for x, y in samples]
      hits = [location for location in hits if location is not None]
      if not hits:
        break
      heights = [location.z for location in hits]
      if tiltShare > 0 and len(hits) >= 3:
        points = numpy.array([list(location) for location in hits])
        fit = numpy.linalg.lstsq(numpy.column_stack([points[:, :2], numpy.ones(len(points))]), points[:, 2], rcond=None)[0]
        normal = mathutils.Vector((-fit[0], -fit[1], 1.0)).normalized()
        leaning = mathutils.Vector((0.0, 0.0, 1.0)).lerp(normal, tiltShare).normalized()
        turn = heading(sceneObject)
        sceneObject.rotation_mode = "XYZ"
        sceneObject.rotation_euler = (mathutils.Vector((0, 0, 1)).rotation_difference(leaning) @ mathutils.Quaternion((0, 0, 1), turn)).to_euler("XYZ")
        bpy.context.view_layer.update()
      if onto is None:
        lift = min(heights) - footprint(sceneObject)[0]
      else:
        lift = restingLift(sceneObject, surfaces, dropFrom)
        if lift is None:
          hits = []
          break
      sceneObject.location.z += lift - depth
    if not hits:
      missed.append(sceneObject.name)
      continue
    bpy.context.view_layer.update()
    bottom, top, _ = footprint(sceneObject)
    settled.append(describeCopy(sceneObject) | {"under": bridgeObjects.roundVector([min(heights), max(heights)], 2), "spans": bridgeObjects.roundVector([bottom, top], 2)})
  if missed:
    raise ValueError(f"Nothing under {missed} to settle onto" + (f" ('{onto}' lies elsewhere)" if onto is not None else ""))
  return {"settled": settled}


commands = {
  "placeCopies": (placeCopies, True),
  "settleObjects": (settleObjects, True),
}
