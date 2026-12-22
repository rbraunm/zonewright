"""Furnishing a way: lamps, posts, carts or trees set along a graded route or a drawn line, on its edges, each seated on the ground with
its own light and flame, off plots and out of the water. One set is one collection and is laid again whole. Runs under Blender's Python."""
import json
import math
import random

import bpy
import mathutils
import numpy

import bridgeEnvironment
import bridgeExport
import bridgeGrading
import bridgeHousing
import bridgeMeshAccess
import bridgeObjects
import bridgeSweep

streetProperty = "zonewrightStreet"
sideChoices = {"both": (1, -1), "left": (-1,), "right": (1,), "alternate": (1, -1)}
plotMargin = 1.0
seatAbove, seatBelow = 14.0, 40.0
# How long an emitter on a way runs, as the client's own lasting flames state it, in milliseconds.
flameLifespan = 4000000


def wayPoints(way):
  """The line of a way and half its width: a graded route's by name, or [[x, y, z], ...] with a width."""
  if isinstance(way, dict):
    if set(way) != {"path", "width"}:
      raise ValueError(f"way is a graded route's name or {{\"path\": [[x, y, z], ...], \"width\": w}}, got {way!r}")
    points = numpy.array(way["path"], dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 2:
      raise ValueError("A way's path is at least two [x, y, z] points on its floor")
    return points, way["width"] / 2
  terrain = bpy.data.collections.get(bridgeExport.terrainCollectionName)
  routes = {}
  for owner in [] if terrain is None else terrain.all_objects:
    for feature in bridgeGrading.definedFeatures(owner) if owner.type == "MESH" else []:
      if feature["kind"] == bridgeGrading.routeKind:
        routes[feature["name"]] = feature["definition"]
  if way not in routes:
    raise ValueError(f"No graded route '{way}'; routes: {sorted(routes)}")
  definition, surfaces = routes[way], bridgeMeshAccess.PlayerSurfaces()
  points = []
  for point in definition["points"]:
    if len(point) > 2 and point[2] is not None:
      points.append([float(value) for value in point[:3]])
      continue
    ground = surfaces.footingBelow(mathutils.Vector((point[0], point[1], 5000)), 1e5)
    points.append([float(point[0]), float(point[1]), ground.z])
  return numpy.array(points), max(definition["widths"]) / 2


def furnishWay(name, way, source, spacing, side="alternate", offset=2.0, turnDegrees=0.0, scale=(1.0, 1.0), light=None, emitter=None, seed=0):
  """Set copies of source along a way, replacing the set of that name."""
  if side not in sideChoices:
    raise ValueError(f"side is one of {list(sideChoices)}, got {side!r}")
  if spacing <= 0 or not 0 < scale[0] <= scale[1]:
    raise ValueError(f"spacing and scale [least, most] are positive, got {spacing} and {scale}")
  for given, keys in ((light, {"height", "color", "radius"}), (emitter, {"height", "definition"})):
    if given is not None and set(given) != keys:
      raise ValueError(f"{sorted(keys)} are what it takes, got {sorted(given)}")
  sourceObject = bridgeMeshAccess.requireObject(source)
  points, half = wayPoints(way)
  old = bpy.data.collections.get(name)
  if old is not None:
    if streetProperty not in old:
      raise ValueError(f"'{name}' is a collection of another kind")
    if sourceObject.name in old.objects:
      raise ValueError(f"The source '{source}' stands in the set '{name}', which laying it again replaces")
    bpy.data.batch_remove([*(item.data for item in old.objects if item.type == "LIGHT"), *old.objects])
  surfaces, swim = bridgeMeshAccess.PlayerSurfaces(), bridgeMeshAccess.swimSurfaces()
  plots = [bridgeHousing.footprint(plot, plotMargin) for plot in bridgeHousing.plotObjects()]
  destination = bridgeObjects.targetCollection(name)
  destination[streetProperty] = json.dumps({"way": way, "source": source, "spacing": spacing, "side": side, "offset": offset, "turnDegrees": turnDegrees, "scale": list(scale), "light": light, "emitter": emitter, "seed": seed})
  generator = random.Random(seed)
  runs = numpy.diff(points, axis=0)
  lengths = numpy.linalg.norm(runs[:, :2], axis=1)
  marks = numpy.concatenate([[0], numpy.cumsum(lengths)])
  count = max(1, int(marks[-1] // spacing) + 1)
  first = (marks[-1] - (count - 1) * spacing) / 2
  placed, skipped, lights, emitters = [], 0, [], []
  for index in range(count):
    along = first + index * spacing
    leg = min(int(numpy.searchsorted(marks, along, side="right")) - 1, len(runs) - 1)
    share = (along - marks[leg]) / max(lengths[leg], 1e-9)
    middle, tangent = points[leg] + runs[leg] * share, runs[leg][:2] / max(lengths[leg], 1e-9)
    right = numpy.array([tangent[1], -tangent[0]])
    for turn in sideChoices[side] if side != "alternate" else (sideChoices[side][index % 2],):
      at = middle[:2] + right * turn * (half + offset)
      footing = surfaces.footingOn(mathutils.Vector((*at, middle[2] + seatAbove)), seatAbove + seatBelow)
      if footing is None or footing.normal.z < 0.8 or any(bridgeSweep.insideOutline(*at, plot) for plot in plots) or bridgeMeshAccess.waterDepthAt(swim, surfaces, footing.point) is not None:
        skipped += 1
        continue
      copy = sourceObject.copy()
      copy.name = f"{name}{len(placed) + 1}"
      factor = generator.uniform(*scale)
      inward = -right * turn
      heading = mathutils.Quaternion((0, 0, 1), math.atan2(inward[1], inward[0]) + math.radians(turnDegrees))
      copy.rotation_mode = "QUATERNION"
      copy.rotation_quaternion = heading
      copy.scale = [component * factor for component in sourceObject.scale]
      copy.location = footing.point
      copy.hide_render = copy.hide_viewport = False
      destination.objects.link(copy)
      placed.append(copy.name)
      if light is not None:
        lights.append({"name": f"LIB_{name}{len(placed)}", "position": [*footing.point[:2], footing.point.z + light["height"] * factor], "color": light["color"], "radius": light["radius"]})
      if emitter is not None:
        emitters.append({"name": f"{name}Flame{len(placed)}", "position": [*footing.point[:2], footing.point.z + emitter["height"] * factor], "definition": emitter["definition"], "lifespan": flameLifespan, "alwaysVisible": None})
  if not placed:
    raise ValueError(f"No place along the way takes one: all {skipped} stand on a plot, in water, on a bank or over no ground")
  if lights:
    bridgeEnvironment.placeLights(lights, name, None)
  if emitters:
    bridgeEnvironment.placeEmitters(emitters, name, None)
  bpy.context.view_layer.update()
  return {"set": name, "placed": len(placed), "skipped": skipped, "lights": len(lights), "flames": len(emitters), "replaced": old is not None}


commands = {"furnishWay": (furnishWay, True)}
