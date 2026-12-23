"""Rock filled into the holes standing rock leaves: a slot between a cliff's crest and the ground's wall, a crack where two cliffs meet, a
shaft behind a scarp. A player who drops into one is shut in there, often inside the hollow rock. The fill is a lid of the same rock at
its lips' height, from wall to wall of the hole as it is at that height. Kept with its definition, so it is laid again after the rock round
it changes. Runs under Blender's Python."""
import json
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import mathutils.geometry
import mathutils.kdtree
import numpy

import bridgeCliffs
import bridgeExport
import bridgeHousing
import bridgeMeshAccess
import bridgeObjects
import bridgeShade
import bridgeSweep

pocketProperty = "zonewrightPocket"
pocketDefaults = {"crestMaterial": None, "worldUnitsPerRepeat": 60.0, "seed": 0, "farthest": 160.0}
# The hole is felt out in steps this long.
cell = 3.0
# The lid lies this far under its lips, so it ends at the rock and does not run out over them.
underLips = 0.5
# Its edge runs this far into the rock it meets, and the edge is looked for in this many directions from each place beside it.
intoRock, edgeLooks = 1.0, 16
# Its inner points stand about this far apart, raised up to this much: less than the smallest body's step, so no dent in it holds anyone.
innerSpacing, roughness = 13.0, 2.2


def lidPlane(lips):
  """The height of the lid as (across x, across y, at the middle), and the middle: level through one lip, sloped along the line of two,
  the best plane through more."""
  points = numpy.array(lips, dtype=float)
  middle = points[:, :2].mean(axis=0)
  slope = numpy.linalg.lstsq(points[:, :2] - middle, points[:, 2] - points[:, 2].mean(), rcond=None)[0]
  return slope, middle, float(points[:, 2].mean()) - underLips


class Hole:
  """The open space at the lid's height, felt out from a place in it."""

  def __init__(self, inside, lips, farthest, existing):
    self.slope, self.middle, self.level = lidPlane(lips)
    self.inside, self.farthest = numpy.array(inside, dtype=float), farthest
    positions, triangles = bridgeMeshAccess.selectedTriangles([owner for owner in bridgeShade.terrainMeshes() if owner is not existing], bridgeMeshAccess.solidFaces)
    corners = positions[triangles]
    reach = farthest + 20
    near = ((corners[..., :2].max(axis=1) > self.inside - reach) & (corners[..., :2].min(axis=1) < self.inside + reach)).all(axis=1)
    if not near.any():
      raise ValueError(f"No rock stands within {farthest:g} of {inside}")
    used, renumbered = numpy.unique(triangles[near], return_inverse=True)
    self.tree = mathutils.bvhtree.BVHTree.FromPolygons(positions[used].tolist(), renumbered.reshape(-1, 3).tolist())

  def height(self, x, y):
    return self.level + float(numpy.dot(self.slope, numpy.array([x, y]) - self.middle))

  def at(self, x, y):
    return mathutils.Vector((x, y, self.height(x, y)))

  def rockAhead(self, start, end):
    run = end - start
    return self.tree.ray_cast(start, run.normalized(), run.length)[0]

  def place(self, column, row):
    return self.at(self.inside[0] + column * cell, self.inside[1] + row * cell)

  def feel(self):
    """Every cell of the hole, and the points where its edge meets rock."""
    found, queue, edge = {(0, 0)}, [(0, 0)], set()
    while queue:
      column, row = queue.pop()
      here = self.place(column, row)
      for across, along in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        other = (column + across, row + along)
        if other in found:
          continue
        there = self.place(*other)
        if self.rockAhead(here, there) is not None:
          edge.add((column, row))
          continue
        if (there.xy - mathutils.Vector(self.inside)).length > self.farthest:
          raise ValueError(f"The hole runs on past {self.farthest:g} from {self.inside.tolist()}, by {[round(value) for value in there]}: some side of it is open at that height. Give its lips lower, or more of them where it slopes")
        found.add(other)
        queue.append(other)
    rim = []
    for column, row in edge:
      here = self.place(column, row)
      for look in range(edgeLooks):
        turn = 2 * math.pi * look / edgeLooks
        far = self.at(here.x + 2.5 * cell * math.cos(turn), here.y + 2.5 * cell * math.sin(turn))
        met = self.rockAhead(here, far)
        if met is not None:
          rim.append(met + (far - here).normalized() * intoRock)
    return found, rim


def lidMesh(hole, found, rim, generator):
  """The lid's vertices and triangles: the hole's edge as it stands, and rough rock inside it."""
  kept = {}
  for point in rim:
    kept.setdefault((round(point.x / 1.2), round(point.y / 1.2)), point)
  points = list(kept.values())
  edges = mathutils.kdtree.KDTree(max(1, len(points)))
  for index, point in enumerate(points):
    edges.insert((point.x, point.y, 0), index)
  edges.balance()
  inner = {}
  for column, row in sorted(found):
    block = (math.floor(column * cell / innerSpacing), math.floor(row * cell / innerSpacing))
    inner.setdefault(block, []).append((column, row))
  for cells in inner.values():
    point = hole.place(*generator.choice(cells))
    if edges.find((point.x, point.y, 0))[2] > innerSpacing * 0.4:
      points.append(point + mathutils.Vector((0, 0, generator.uniform(0, roughness))))
  if len(points) < 3:
    raise ValueError("The hole is too narrow at that height for a lid")
  flat, _, faces, sources, _, _ = mathutils.geometry.delaunay_2d_cdt([point.to_2d() for point in points], [], [], 0, 0.01)
  vertices = [(place.x, place.y, points[source[0]].z) for place, source in zip(flat, sources)]
  # Kept where the hole is: a triangle reaching across a tongue of rock is let go.
  triangles = []
  for face in faces:
    middle = sum((mathutils.Vector(vertices[corner]) for corner in face), mathutils.Vector()) / 3
    column, row = round((middle.x - hole.inside[0]) / cell), round((middle.y - hole.inside[1]) / cell)
    if any((column + across, row + along) in found for across in (-1, 0, 1) for along in (-1, 0, 1)):
      a, b, c = (mathutils.Vector(vertices[corner]) for corner in face)
      triangles.append(tuple(face) if (b - a).cross(c - a).z > 0 else (face[0], face[2], face[1]))
  return numpy.array(vertices), triangles


def fillPocket(name, given):
  """Lay a lid of rock over a hole, or lay again the one of that name with what is given changed."""
  existing = bpy.data.objects.get(name)
  if existing is not None and pocketProperty not in existing:
    raise ValueError(f"'{name}' is an object of another kind")
  definition = pocketDefaults | ({} if existing is None else json.loads(existing[pocketProperty])) | given
  missing = sorted({"inside", "lips", "material"} - set(definition))
  if missing:
    raise ValueError(f"A new fill needs its {', '.join(missing)}; '{name}' was not laid before")
  if len(definition["inside"]) != 2 or not definition["lips"] or any(len(lip) != 3 for lip in definition["lips"]):
    raise ValueError("inside is [x, y] in the hole, and lips [[x, y, z], ...] at least one place on its edge")
  materials = [definition["material"]] + ([] if definition["crestMaterial"] is None else [definition["crestMaterial"]])
  bridgeCliffs.requireBands([{"from": 0, "material": material} for material in materials], materials[0])
  hole = Hole(definition["inside"], definition["lips"], definition["farthest"], existing)
  found, rim = hole.feel()
  places = {cellPlace: hole.place(*cellPlace) for cellPlace in found}
  for plot in bridgeHousing.plotObjects():
    outline, ground = bridgeHousing.footprint(plot, 0.0), plot.matrix_world.translation.z
    if any(ground < place.z + 60 and bridgeSweep.insideOutline(place.x, place.y, outline) for place in places.values()):
      raise ValueError(f"{plot.name} lies in the hole: give its players a way out of it")
  vertices, faces = lidMesh(hole, found, rim, random.Random(definition["seed"]))
  deepest = 0.0
  for place in places.values():
    under = hole.tree.ray_cast(place, mathutils.Vector((0, 0, -1)))
    deepest = max(deepest, under[3] or 0.0)
  mesh = bpy.data.meshes.new(name)
  mesh.from_pydata(vertices.tolist(), [], faces)
  for material in materials:
    mesh.materials.append(bpy.data.materials[material])
  mesh.polygons.foreach_set("material_index", [len(materials) - 1] * len(faces))
  mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", bridgeCliffs.faceProjection(vertices, faces, definition["worldUnitsPerRepeat"]).astype(numpy.float32).ravel())
  mesh.shade_flat()
  if existing is None:
    owner = bpy.data.objects.new(name, mesh)
    bridgeObjects.targetCollection(bridgeExport.terrainCollectionName).objects.link(owner)
  else:
    owner, old = existing, existing.data
    owner.data = mesh
    if old.users == 0:
      bpy.data.meshes.remove(old)
  owner[pocketProperty] = json.dumps(definition)
  bpy.context.view_layer.update()
  return {"name": owner.name, "area": len(found) * cell * cell, "deepest": round(deepest, 1), "heights": [round(float(vertices[:, 2].min()), 1), round(float(vertices[:, 2].max()), 1)], "triangles": len(faces), "rebuilt": existing is not None}


def getPockets():
  return {"pockets": [{"name": owner.name, "triangles": len(owner.data.polygons)} | json.loads(owner[pocketProperty]) for owner in bpy.context.scene.objects if pocketProperty in owner]}


commands = {
  "fillPocket": (fillPocket, True),
  "getPockets": (getPockets, False),
}
