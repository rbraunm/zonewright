"""Planting: a palette of models spread over whole regions at once, each kind where it would grow or fall. Plants gather in clumps, thin
out toward the clump's edge, keep to the slopes they hold on to, and favor the foot of a wall, the water's edge or open ground; nothing
stands on a plot, on a graded way, in water, or inside something already there. A planting is one collection and is planted again whole
from its palette. Runs under Blender's Python."""
import json
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import mathutils.kdtree
import numpy

import bridgeExport
import bridgeGrading
import bridgeHousing
import bridgeMeshAccess
import bridgeModels
import bridgeObjects
import bridgeSweep

plantingProperty = "zonewrightPlanting"
paletteKeys = {
  # What is copied (an object's name), how many per 10,000 square units, and its size, times the source's own.
  "source": None, "per10k": 1.0, "scale": [0.8, 1.25],
  # The ground it stands on, in degrees from level, and how far it is sunk into it, a share of its height; lean tips it with the ground.
  "slope": [0, 32], "sink": 0.04, "lean": 0.0,
  # Clumps of [least, most], thinning out over `spread`; 1 to 1 stands alone.
  "clump": [1, 1], "spread": 30.0,
  # wallFoot, water, open, or null for anywhere, within about `within` of it.
  "favors": None, "within": 60.0,
  # How near another thing planted before it, middle to middle, as a share of both widths.
  "apart": 0.5,
}
favors = (None, "wallFoot", "water", "open")
plotMargin, routeMargin, objectMargin = 6.0, 4.0, 3.0
densityArea = 10000.0
# A model reaching less than this share of its height under its origin has roots there, not half its body.
rootShare = 0.3
# Past this many times `within` of what it favors a kind does not grow at all, however few have found a place.
favorReach = 1.8
wallProbeHeight, wallReach = 14.0, 260.0
probes = [mathutils.Vector((math.cos(math.radians(angle)), math.sin(math.radians(angle)), 0)) for angle in range(0, 360, 45)]


def requirePalette(palette):
  if not palette:
    raise ValueError("A planting needs a palette: at least one {source, per10k, ...}")
  entries = []
  for entry in palette:
    unknown = sorted(set(entry) - set(paletteKeys))
    if unknown or "source" not in entry:
      raise ValueError(f"A palette entry takes {list(paletteKeys)} and needs its source, got {entry!r}")
    merged = paletteKeys | entry
    if merged["favors"] not in favors:
      raise ValueError(f"favors is one of {list(favors)}, got {merged['favors']!r}")
    if merged["per10k"] <= 0 or not 0 < merged["scale"][0] <= merged["scale"][1] or not 1 <= merged["clump"][0] <= merged["clump"][1]:
      raise ValueError(f"per10k and scale are positive and clump is [least, most] from 1, got {entry!r}")
    bridgeMeshAccess.requireObject(merged["source"])
    entries.append(merged)
  return entries


class Kept:
  """The ground a planting leaves clear, in plan: plots, graded ways, water, and what already stands."""

  def __init__(self, leftOut):
    self.plots = [bridgeHousing.footprint(plot, plotMargin) for plot in bridgeHousing.plotObjects()] + [bridgeHousing.apartmentFootprint(home, plotMargin) for home in bridgeHousing.apartmentObjects()]
    self.ways = []
    terrain = bpy.data.collections.get(bridgeExport.terrainCollectionName)
    self.ground = [member for member in terrain.all_objects if member.type == "MESH"] if terrain is not None else []
    if not self.ground:
      raise ValueError(f"No ground to plant on: the '{bridgeExport.terrainCollectionName}' collection holds no mesh")
    for owner in self.ground:
      for feature in bridgeGrading.definedFeatures(owner):
        if feature["kind"] == bridgeGrading.routeKind:
          definition = feature["definition"]
          points = numpy.array([point[:2] for point in definition["points"]], dtype=float)
          self.ways.append((points, max(definition["widths"]) / 2 + routeMargin))
    self.standing = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    names = {owner.name for owner in self.ground}
    for owner in bridgeMeshAccess.playerSolidObjects():
      if owner.name in names or owner.get(plantingProperty) in leftOut:
        continue
      corners = numpy.array([corner[:] for corner in bridgeMeshAccess.worldBoundsCorners(owner, depsgraph)])
      self.standing.append((corners.min(axis=0) - objectMargin, corners.max(axis=0) + objectMargin))
    self.low = numpy.array([low for low, _ in self.standing]).reshape(-1, 3)
    self.high = numpy.array([high for _, high in self.standing]).reshape(-1, 3)

  def holds(self, x, y, z, size):
    """Whether a thing `size` wide at a point would stand on a plot, in what stands there, or over a way with its trunk or its branches."""
    if any(bridgeSweep.insideOutline(x, y, plot) for plot in self.plots):
      return True
    point = numpy.array([x, y])
    for points, half in self.ways:
      starts, runs = points[:-1], numpy.diff(points, axis=0)
      along = numpy.clip(((point - starts) * runs).sum(axis=1) / numpy.maximum((runs * runs).sum(axis=1), 1e-9), 0, 1)
      if numpy.linalg.norm(starts + runs * along[:, None] - point, axis=1).min() < half + 0.4 * size:
        return True
    at = numpy.array([x, y, z])
    return bool(len(self.low) and ((self.low <= at) & (at <= self.high)).all(axis=1).any())


def keepPaletteSource(modelFolder, name, clientModel, collection):
  """A client model kept in the file for plantings to copy: never drawn, exported or stood on itself."""
  if name in bpy.data.objects:
    return {"source": name, "placed": False}
  bridgeModels.placeModel(modelFolder, name, [0, 0, 0], 0, 1, 0, False, collection, "object", clientModel, None)
  source = bpy.data.objects[name]
  source.hide_render = source.hide_viewport = True
  return {"source": name, "placed": True}


def nearestWall(surfaces, ground):
  """How far the nearest wall stands from a point on the ground, seen level over the plants' heads."""
  origin = ground + mathutils.Vector((0, 0, wallProbeHeight))
  runs = [(hit - origin).length for direction in probes if (hit := surfaces.cast(origin, direction, wallReach)) is not None]
  return min(runs, default=wallReach)


class Ground:
  """Everything of the terrain players stand on, in one tree: a zone's ground is one mesh and many cliffs, and a cast against each in turn
  costs as many times as much."""

  def __init__(self, owners):
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    positions, triangles, names, offset = [], [], [], 0
    for owner in owners:
      faces = bridgeMeshAccess.meshFaces(owner, depsgraph)
      solid = bridgeMeshAccess.solidFaces(faces)
      matrix = numpy.array(owner.matrix_world)
      positions.append(faces.positions @ matrix[:3, :3].T + matrix[:3, 3])
      triangles.append(faces.triangles[solid] + offset)
      slots = [None if material is None else material.name for material in faces.materials] + [None]
      names += [slots[slot] for slot in faces.slots[solid]]
      offset += len(faces.positions)
    self.materials = names
    positions = numpy.concatenate(positions)
    self.tree = mathutils.bvhtree.BVHTree.FromPolygons(positions.tolist(), numpy.concatenate(triangles).tolist())
    self.surfaces = bridgeMeshAccess.PlayerSurfaces(trees=[bridgeMeshAccess.surfaceTree("terrain", mathutils.Matrix.Identity(4), self.tree, positions)])

  def materialAt(self, point):
    return self.materials[self.tree.find_nearest(point)[2]]


def waterTree():
  points = [body.matrix_world @ vertex.co for body in bridgeMeshAccess.waterBodies() for vertex in body.data.vertices]
  tree = mathutils.kdtree.KDTree(len(points))
  for index, point in enumerate(points):
    tree.insert(point, index)
  tree.balance()
  return tree if points else None


def plant(name, given):
  """Plant a palette over regions as one planting, or plant again the one of that name with what is given changed."""
  if not name.strip():
    raise ValueError("A planting needs a name: its collection's")
  old = bpy.data.collections.get(name)
  if old is not None and plantingProperty not in old:
    raise ValueError(f"'{name}' is a collection of another kind")
  spec = {"seed": 0, "notOn": []} | ({} if old is None else json.loads(old[plantingProperty])) | given
  if not {"regions", "palette"} <= set(spec):
    raise ValueError(f"A new planting needs its regions and palette; '{name}' was not planted before")
  regions, palette, seed, notOn = (spec[key] for key in ("regions", "palette", "seed", "notOn"))
  entries = requirePalette(palette)
  prisms = bridgeSweep.regionPrisms()
  known = {prism[0]: prism for prism in prisms}
  if set(notOn) - {material.name for material in bpy.data.materials}:
    raise ValueError(f"notOn names no materials of the file: {sorted(set(notOn) - {material.name for material in bpy.data.materials})}")
  if not regions or set(regions) - set(known):
    raise ValueError(f"Name regions to plant; unknown: {sorted(set(regions) - set(known))}; regions: {sorted(known)}")
  if old is not None:
    if any(member.name == entry["source"] for member in old.objects for entry in entries):
      raise ValueError(f"A palette source stands in planting '{name}' itself, which planting replaces; keep the sources in a collection of their own")
    bpy.data.batch_remove(list(old.objects))
  kept = Kept({name})
  terrain = Ground(kept.ground)
  surfaces = terrain.surfaces
  swim, water = bridgeMeshAccess.swimSurfaces(), waterTree()
  destination = bridgeObjects.targetCollection(name)
  destination[plantingProperty] = json.dumps(spec)
  depsgraph = bpy.context.evaluated_depsgraph_get()
  taken = []
  cells = {}
  counts = []
  cellSide = 40.0
  for order, entry in enumerate(entries):
    source = bpy.data.objects[entry["source"]]
    corners = numpy.array([corner[:] for corner in bridgeMeshAccess.worldBoundsCorners(source, depsgraph)])
    extent = corners.max(axis=0) - corners.min(axis=0)
    # A plant's origin is where it leaves the ground, its roots modeled under it; a rock's is its middle, so it is set on its underside.
    under = source.matrix_world.translation.z - corners[:, 2].min()
    under = under if under > rootShare * extent[2] else 0.0
    width = max(extent[0], extent[1])
    placed = 0
    for region in regions:
      _, outline, bottom, top, area, _ = known[region]
      generator = random.Random(f"{seed}:{order}:{region}")
      low, high = outline.min(axis=0), outline.max(axis=0)
      wanted = generator.uniform(0.9, 1.1) * entry["per10k"] * area / densityArea
      wanted = int(wanted) + (generator.random() < wanted % 1)
      made = 0
      for _ in range(max(40, wanted * 14)):
        if made >= wanted:
          break
        center = generator.uniform(low[0], high[0]), generator.uniform(low[1], high[1])
        members = generator.randint(*entry["clump"])
        for member in range(members):
          angle, reach = generator.uniform(0, math.tau), entry["spread"] * generator.random() ** 1.3 if member else 0.0
          x, y = center[0] + math.cos(angle) * reach, center[1] + math.sin(angle) * reach
          if made >= wanted or not bridgeSweep.insideOutline(x, y, outline):
            continue
          footing = surfaces.footingOn(mathutils.Vector((x, y, top)), top - bottom)
          if footing is None:
            break
          ground, normal = footing.point, footing.normal
          slope = math.degrees(math.acos(min(1.0, normal.z)))
          if not entry["slope"][0] <= slope <= entry["slope"][1]:
            # Where the first of a clump finds no place there is no clump: the others are only judged by where it stands.
            if member == 0:
              break
            continue
          holder = next((prism[0] for prism in prisms if prism[2] <= ground.z <= prism[3] and bridgeSweep.insideOutline(x, y, prism[1])), None)
          if holder != region and holder not in regions:
            if holder is None or member == 0:
              break
            continue
          # Clumps are favored whole: the first decides for the rest.
          if member == 0 and entry["favors"] is not None:
            away = nearestWall(surfaces, ground) if entry["favors"] != "water" else (wallReach if water is None else water.find(ground)[2])
            chance = math.exp(-away / entry["within"]) if entry["favors"] != "open" else 1 - math.exp(-away / entry["within"])
            if chance < math.exp(-favorReach) or generator.random() > chance:
              break
          depth = bridgeMeshAccess.waterDepthAt(swim, surfaces, ground)
          factor = generator.uniform(*entry["scale"])
          size = width * factor
          if depth is not None and depth > 0.2 or kept.holds(x, y, ground.z + 1, size) or notOn and terrain.materialAt(ground) in notOn:
            continue
          cell = (int(x // cellSide), int(y // cellSide))
          reachCells = int((size + 60) * entry["apart"] // cellSide) + 1
          near = [taken[index] for dx in range(-reachCells, reachCells + 1) for dy in range(-reachCells, reachCells + 1) for index in cells.get((cell[0] + dx, cell[1] + dy), ())]
          if any(math.hypot(x - a, y - b) < entry["apart"] * (size + other) / 2 and abs(ground.z - c) < 40 for a, b, c, other in near):
            continue
          copy = source.copy()
          turn = mathutils.Quaternion((0, 0, 1), generator.uniform(0, math.tau))
          if entry["lean"]:
            turn = mathutils.Quaternion().slerp(mathutils.Vector((0, 0, 1)).rotation_difference(normal), entry["lean"]) @ turn
          copy.rotation_mode = "QUATERNION"
          copy.rotation_quaternion = turn @ source.matrix_world.to_quaternion()
          copy.scale = [component * factor for component in source.scale]
          copy.location = ground + mathutils.Vector((0, 0, (under - entry["sink"] * extent[2]) * factor))
          copy.hide_render = copy.hide_viewport = False
          copy[plantingProperty] = name
          destination.objects.link(copy)
          cells.setdefault(cell, []).append(len(taken))
          taken.append((x, y, ground.z, size))
          made += 1
          placed += 1
    counts.append({"source": entry["source"], "placed": placed})
  bpy.context.view_layer.update()
  return {"planting": name, "regions": regions, "placed": len(taken), "bySource": counts, "replaced": old is not None}


def getPlantings():
  return {"plantings": [{"name": collection.name, "count": len(collection.objects)} | json.loads(collection[plantingProperty]) for collection in bpy.data.collections if plantingProperty in collection]}


commands = {
  "plant": (plant, True),
  "keepPaletteSource": (keepPaletteSource, True),
  "getPlantings": (getPlantings, False),
}
