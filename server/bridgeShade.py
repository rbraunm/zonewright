"""Shade baked into the ground: how much of the open sky each point of the terrain sees, kept as the share of scene light its vertices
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
shadeProperty = "zonewrightShadeBaked"
nudge = 0.6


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


def bakeShade(strength=0.75, reach=240.0, rays=20, floor=0.18):
  """Bake every terrain mesh's shade; strength 0 takes it back."""
  if not 0 <= strength <= 1 or not 0 <= floor <= 1 or reach <= 0 or not 4 <= rays <= 128:
    raise ValueError(f"strength and floor run from 0 to 1, reach is positive and rays 4 to 128, got {strength}, {floor}, {reach}, {rays}")
  meshes = terrainMeshes()
  if strength == 0:
    for owner in meshes:
      attribute = owner.data.attributes.get(shadeAttribute)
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
    evaluated = owner.evaluated_get(depsgraph).to_mesh()
    try:
      count = len(evaluated.vertices)
      if count != len(owner.data.vertices):
        raise ValueError(f"'{owner.name}' draws other vertices than it holds (a modifier); it cannot keep a shade")
      points, normals = numpy.empty(count * 3), numpy.empty(count * 3)
      evaluated.vertices.foreach_get("co", points)
      evaluated.vertex_normals.foreach_get("vector", normals)
    finally:
      owner.evaluated_get(depsgraph).to_mesh_clear()
    matrix = numpy.array(owner.matrix_world)
    points = points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    normals = normals.reshape(-1, 3) @ numpy.linalg.inv(matrix[:3, :3])
    normals /= numpy.maximum(numpy.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
    shares = numpy.ones(count, dtype=numpy.float32)
    up = mathutils.Vector((0, 0, 1))
    cast = tree.ray_cast
    for index, (point, normal) in enumerate(zip(points.tolist(), normals.tolist())):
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
  return {"meshes": done}


commands = {"bakeShade": (bakeShade, True)}
