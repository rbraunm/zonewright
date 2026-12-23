"""Rock laid over the holes that standing rock leaves, where players drop in and are shut in: the slot between a cliff's crest and the
ground's wall, a crack where two cliffs meet, a shaft behind a scarp. pocketFills finds them in the lanes and hangs a surface between
their rims; this makes it rock like the rock round it. The gaps under rock that lead into the same places get invisible walls. Runs
under Blender's Python."""
import json
import math
import random

import bpy
import mathutils
import mathutils.bvhtree
import mathutils.geometry
import numpy

import bridgeBoundaries
import bridgeCliffs
import bridgeExport
import bridgeObjects

pocketProperty = "zonewrightPocketFill"
# A fill's points: along its rim, and inside it, raised by up to this much, which is less than the smallest body's step.
rimSpacing, innerSpacing, roughness = 2.5, 11.0, 2.2
# The rim's points lie this far under the rock they meet, so no edge flickers through it.
underRim = 0.3


def nearestCliff(point):
  """The cliff whose rock lies nearest a point, or None without cliffs."""
  nearest, best = None, None
  for owner in bpy.context.scene.objects:
    if bridgeCliffs.cliffProperty in owner:
      found, place, _, _ = owner.closest_point_on_mesh(owner.matrix_world.inverted() @ mathutils.Vector(point))
      away = (owner.matrix_world @ place - mathutils.Vector(point)).length if found else None
      if away is not None and (best is None or away < best):
        nearest, best = owner, away
  return nearest


def fillMesh(rim, cells, generator):
  """The vertices and upward triangles of a fill, none of its cells left open."""
  points, taken = [], {}

  def add(point, apart):
    """Take a point no nearer another than `apart`, blocks of innerSpacing holding those taken."""
    block = (math.floor(point[0] / innerSpacing), math.floor(point[1] / innerSpacing))
    near = [other for across in (-1, 0, 1) for along in (-1, 0, 1) for other in taken.get((block[0] + across, block[1] + along), ())]
    if any(math.hypot(point[0] - other[0], point[1] - other[1]) < apart for other in near):
      return
    taken.setdefault(block, []).append(point)
    points.append(point)

  for x, y, z in rim:
    add((x, y, z - underRim), rimSpacing)
  for x, y, z in generator.sample(cells, len(cells)):
    add((x, y, z + generator.uniform(0, roughness)), innerSpacing * 0.7)
  covered = {(math.floor(x), math.floor(y)) for x, y, _ in rim + cells}
  over = lambda place: any((math.floor(place.x) + across, math.floor(place.y) + along) in covered for across in (-1, 0, 1) for along in (-1, 0, 1))
  while True:
    flat, _, faces, sources, _, _ = mathutils.geometry.delaunay_2d_cdt([mathutils.Vector(point[:2]) for point in points], [], [], 0, 0.001)
    vertices = [mathutils.Vector((place.x, place.y, points[source[0]][2])) for place, source in zip(flat, sources)]
    triangles = []
    for face in faces:
      a, b, c = (vertices[corner] for corner in face)
      # None that leaves the hole on its way, as a sliver across a bay of the rim does.
      if all(over(place) for place in ((a + b + c) / 3, a.lerp(b, 0.5), b.lerp(c, 0.5), c.lerp(a, 0.5))):
        triangles.append(tuple(face) if (b - a).cross(c - a).z > 0 else (face[0], face[2], face[1]))
    if not triangles:
      return vertices, triangles
    surface = mathutils.bvhtree.BVHTree.FromPolygons(vertices, triangles)
    missed = [cell for cell in cells if surface.ray_cast(mathutils.Vector((cell[0], cell[1], cell[2] + 1000.0)), mathutils.Vector((0, 0, -1)))[0] is None]
    held = {(point[0], point[1]) for point in points}
    missed = [cell for cell in missed if (cell[0], cell[1]) not in held]
    if not missed:
      return vertices, triangles
    points += [tuple(cell) for cell in missed]


def buildPocketFills(name, fills, material, crestMaterial, worldUnitsPerRepeat, seed):
  """A mesh of rock over each hole, named name1 on past those there are, in the material given or that of the cliff nearest it."""
  laid, number = [], 1
  for index, fill in enumerate(fills):
    cliff = None if material is not None else nearestCliff(fill["center"])
    if material is None and cliff is None:
      raise ValueError("No built cliff to take the rock's material from: give material")
    definition = {"material": material, "crestMaterial": crestMaterial, "bands": None} if cliff is None else json.loads(cliff[bridgeCliffs.cliffProperty])
    bands = bridgeCliffs.requireBands(definition["bands"], definition["material"])
    crest = definition["crestMaterial"] or bands[-1][1]
    bridgeCliffs.requireBands(None, crest)
    names = list(dict.fromkeys([band[1] for band in bands] + [crest]))
    vertices, triangles = fillMesh(fill["rim"], fill["cells"], random.Random(seed + index))
    if not triangles:
      continue
    while f"{name}{number}" in bpy.data.objects:
      number += 1
    mesh = bpy.data.meshes.new(f"{name}{number}")
    mesh.from_pydata([tuple(vertex) for vertex in vertices], [], triangles)
    for one in names:
      mesh.materials.append(bpy.data.materials[one])
    corners = numpy.array([tuple(vertex) for vertex in vertices])
    placed = corners[numpy.array(triangles)]
    normals = numpy.cross(placed[:, 1] - placed[:, 0], placed[:, 2] - placed[:, 0])
    level = normals[:, 2] > bridgeCliffs.levelCrest * numpy.linalg.norm(normals, axis=1)
    mesh.polygons.foreach_set("material_index", [
      names.index(crest if flat else [band for start, band in bands if start <= height][-1]) for flat, height in zip(level, placed[..., 2].mean(axis=1))])
    mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", bridgeCliffs.faceProjection(corners, triangles, worldUnitsPerRepeat).astype(numpy.float32).ravel())
    mesh.shade_flat()
    owner = bpy.data.objects.new(mesh.name, mesh)
    owner[pocketProperty] = json.dumps({"center": fill["center"], "area": fill["area"], "deepest": fill["deepest"]})
    bridgeObjects.targetCollection(bridgeExport.terrainCollectionName).objects.link(owner)
    laid.append({"name": owner.name, "center": fill["center"], "area": fill["area"], "deepest": fill["deepest"], "triangles": len(triangles)})
  bpy.context.view_layer.update()
  return {"laid": laid}


def buildGapWalls(name, gaps):
  """A boundary across each gap, named name1 on past those there are."""
  walls, number = [], 1
  for gap in gaps:
    positions, faces = [], []
    for x1, y1, x2, y2, bottom, top in gap["walls"]:
      first = len(positions)
      positions += [(x1, y1, bottom), (x1, y1, top), (x2, y2, top), (x2, y2, bottom)]
      faces.append(tuple(range(first, first + 4)))
    while f"{name}{number}" in bpy.data.objects:
      number += 1
    boundary = bridgeBoundaries.linkBoundary(f"{name}{number}", None, positions, faces, {"kind": bridgeBoundaries.gapKind, "length": gap["length"]})
    boundary[pocketProperty] = json.dumps({"center": gap["center"]})
    walls.append({"name": boundary.name, "center": gap["center"], "length": gap["length"], "pieces": len(faces)})
  return {"walls": walls}


def clearPocketFills():
  """Take every fill and gap wall away; their names."""
  gone = [owner for owner in bpy.context.scene.objects if pocketProperty in owner]
  names, meshes = [owner.name for owner in gone], [owner.data for owner in gone]
  bpy.data.batch_remove(gone)
  bpy.data.batch_remove(meshes)
  return {"removed": names}


commands = {
  "buildPocketFills": (buildPocketFills, True),
  "buildGapWalls": (buildGapWalls, True),
  "clearPocketFills": (clearPocketFills, True),
}
