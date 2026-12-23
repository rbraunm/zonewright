"""Light baked into the ground: the shade, and the light round lamps and lit openings. Shade is how much of the open sky each point of the terrain sees, kept as the share of scene light its vertices
take. The client lights a vertex by its normal alone, so a crack, the foot of a wall and the ground under an overhang draw as bright as
an open face turned the same way, and rock reads as wallpaper; its own zones carry that shade as baked light, and so does an exported
one. It is baked, not live: shaping or adding rock leaves it as it was until it is baked again. Runs under Blender's Python."""
import json
import math

import bpy
import mathutils
import mathutils.bvhtree
import numpy

import bridgeCaveLight
import bridgeExport
import bridgeMeshAccess

shadeAttribute = bridgeCaveLight.shadeAttribute
glowAttribute = bridgeCaveLight.glowAttribute
# What a mesh gives off itself, a color per vertex, and the lights it holds, [[x, y, z, reach, red, green, blue], ...] in the world.
ownGlowAttribute = "zonewrightOwnGlow"
glowSourcesProperty = "zonewrightGlowSources"
shadeProperty = "zonewrightShadeBaked"
# The share of a baked light that reaches a face edge on to it, as light thrown about a room does.
glowWrap = 0.3
# Past the stone round an opening (bridgeFrontages.ringOut), which covers the corners of the wall it stands on.
nudge = 0.9
cornerDraw = 0.3


def skyDirections(count):
  """Directions over the half sphere about +Z, thicker toward its top as light falling on a face is, spread by the golden angle."""
  golden = math.pi * (3 - math.sqrt(5))
  directions = []
  for index in range(count):
    height = math.sqrt(1 - (index + 0.5) / count)
    flat = math.sqrt(1 - height * height)
    directions.append(mathutils.Vector((math.cos(golden * index) * flat, math.sin(golden * index) * flat, height)))
  return directions


def terrainMeshes():
  collection = bpy.data.collections.get(bridgeExport.terrainCollectionName)
  meshes = [member for member in collection.all_objects if member.type == "MESH" and not member.hide_render] if collection is not None else []
  if not meshes:
    raise ValueError(f"The '{bridgeExport.terrainCollectionName}' collection holds nothing to shade")
  return meshes


def worldVertices(owner, depsgraph):
  """A mesh's vertices and normals as placed, and each vertex drawn a little toward the middle of the faces it is a corner of, so that a
  ray from a corner starts on its own side of the wall standing there."""
  evaluated = owner.evaluated_get(depsgraph).to_mesh()
  try:
    count = len(evaluated.vertices)
    if count != len(owner.data.vertices):
      raise ValueError(f"'{owner.name}' draws other vertices than it holds (a modifier); it cannot keep baked light")
    points, normals, loops = numpy.empty(count * 3), numpy.empty(count * 3), numpy.empty(len(evaluated.loops), dtype=numpy.int32)
    evaluated.vertices.foreach_get("co", points)
    evaluated.vertex_normals.foreach_get("vector", normals)
    evaluated.loops.foreach_get("vertex_index", loops)
    centers, totals = numpy.empty(len(evaluated.polygons) * 3), numpy.empty(len(evaluated.polygons), dtype=numpy.int32)
    evaluated.polygons.foreach_get("center", centers)
    evaluated.polygons.foreach_get("loop_total", totals)
  finally:
    owner.evaluated_get(depsgraph).to_mesh_clear()
  points = points.reshape(-1, 3)
  middles = numpy.repeat(centers.reshape(-1, 3), totals, axis=0)
  used = numpy.maximum(numpy.bincount(loops, minlength=count), 1)
  inward = numpy.column_stack([numpy.bincount(loops, weights=middles[:, axis], minlength=count) / used for axis in range(3)]) - points
  inward *= numpy.minimum(cornerDraw / numpy.maximum(numpy.linalg.norm(inward, axis=1, keepdims=True), 1e-9), 0.25)
  matrix = numpy.array(owner.matrix_world)
  normals = normals.reshape(-1, 3) @ numpy.linalg.inv(matrix[:3, :3])
  normals /= numpy.maximum(numpy.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
  return points @ matrix[:3, :3].T + matrix[:3, 3], normals, (points + inward) @ matrix[:3, :3].T + matrix[:3, 3]


def castGlow(meshes, tree=None):
  """Bake into meshes what they give off and the light of every source of the scene that reaches them; what stands between a light and a
  face shuts it out only where tree, everything solid, is given. Returns how many meshes hold any."""
  sources = [source for owner in bpy.context.scene.objects if glowSourcesProperty in owner for source in json.loads(owner[glowSourcesProperty])]
  depsgraph, lit = bpy.context.evaluated_depsgraph_get(), 0
  for owner in meshes:
    points, normals, starts = worldVertices(owner, depsgraph)
    low, high = points.min(axis=0), points.max(axis=0)
    glow, own = numpy.zeros(len(points) * 4, dtype=numpy.float32), owner.data.attributes.get(ownGlowAttribute)
    if own is not None:
      own.data.foreach_get("color", glow)
    glow = glow.reshape(-1, 4)
    for x, y, z, reach, *color in sources:
      at = numpy.array([x, y, z])
      if (at + reach < low).any() or (at - reach > high).any():
        continue
      toward = at - points
      distances = numpy.linalg.norm(toward, axis=1)
      near = numpy.flatnonzero(distances < reach)
      facing = (toward[near] * normals[near]).sum(axis=1) / numpy.maximum(distances[near], 1e-6)
      strength = (1 - distances[near] / reach) ** 2 * numpy.where(facing > -0.05, glowWrap + (1 - glowWrap) * numpy.maximum(facing, 0), 0)
      bright = strength > 1 / 510
      near, strength = near[bright], strength[bright]
      if tree is not None:
        for place, index in enumerate(near):
          start = mathutils.Vector(starts[index] + normals[index] * nudge)
          run = mathutils.Vector(at) - start
          if run.length > 1 and tree.ray_cast(start, run.normalized(), run.length - 0.5)[0] is not None:
            strength[place] = 0
      glow[near, :3] += strength[:, None] * numpy.array(color)[None]
    attribute = owner.data.attributes.get(glowAttribute)
    if not (glow[:, :3] > 0).any():
      if attribute is not None:
        owner.data.attributes.remove(attribute)
      continue
    attribute = attribute or owner.data.attributes.new(glowAttribute, "FLOAT_COLOR", "POINT")
    # Light past full keeps its color: held channel by channel it would bleach.
    glow[:, :3] /= numpy.maximum(glow[:, :3].max(axis=1, keepdims=True), 1)
    glow[:, 3] = 1
    attribute.data.foreach_set("color", glow.ravel())
    lit += 1
  return lit


def bakeShade(strength=0.75, reach=240.0, rays=20, floor=0.18):
  """Bake every terrain mesh's shade and the light of the scene's baked sources on it; strength 0 takes both back."""
  if not 0 <= strength <= 1 or not 0 <= floor <= 1 or reach <= 0 or not 4 <= rays <= 128:
    raise ValueError(f"strength and floor run from 0 to 1, reach is positive and rays 4 to 128, got {strength}, {floor}, {reach}, {rays}")
  meshes = terrainMeshes()
  if strength == 0:
    for owner in meshes:
      for name in (shadeAttribute, glowAttribute):
        attribute = owner.data.attributes.get(name)
        if attribute is not None:
          owner.data.attributes.remove(attribute)
      owner.pop(shadeProperty, None)
    return {"meshes": [], "removed": True}
  depsgraph = bpy.context.evaluated_depsgraph_get()
  positions, triangles = bridgeMeshAccess.selectedTriangles(meshes, bridgeMeshAccess.solidFaces)
  tree = mathutils.bvhtree.BVHTree.FromPolygons(positions.tolist(), triangles.tolist())
  directions = skyDirections(rays)
  done = []
  for owner in meshes:
    _, normals, starts = worldVertices(owner, depsgraph)
    count = len(starts)
    shares = numpy.ones(count, dtype=numpy.float32)
    up = mathutils.Vector((0, 0, 1))
    cast = tree.ray_cast
    for index, (point, normal) in enumerate(zip(starts.tolist(), normals.tolist())):
      normal = mathutils.Vector(normal)
      # What a face sees is light from the sky and light thrown back by the land; below the level only the second, taken as half.
      turn = up.rotation_difference(normal)
      origin = mathutils.Vector(point) + normal * nudge
      seen = total = 0.0
      for direction in directions:
        looking = turn @ direction
        weight = 1.0 if looking.z > 0 else 0.5
        total += weight
        hit = cast(origin, looking, reach)
        # Something near shuts the light out; something at the end of the reach hardly does.
        seen += weight if hit[0] is None else weight * (hit[3] / reach) ** 1.5
      shares[index] = seen / total
    attribute = owner.data.attributes.get(shadeAttribute) or owner.data.attributes.new(shadeAttribute, "FLOAT", "POINT")
    baked = numpy.maximum(1 - strength * (1 - shares), floor).astype(numpy.float32)
    attribute.data.foreach_set("value", baked)
    owner[shadeProperty] = json.dumps({"strength": strength, "reach": reach, "rays": rays, "floor": floor})
    done.append({"object": owner.name, "vertices": count, "middling": round(float(numpy.median(baked)), 2), "darkest": round(float(baked.min()), 2)})
  return {"meshes": done, "glowing": castGlow(meshes, tree)}


commands = {"bakeShade": (bakeShade, True)}
