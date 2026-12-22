"""Dressing a scene: snapping to surfaces, scattering, and linking kit assets. Runs under Blender's Python."""
import math
import os

import bpy
import mathutils

import bridgeMeshAccess
import bridgeObjects
import bridgeStructureData

castLift = 1.0
maximumCastDistance = 100000.0
up = mathutils.Vector((0.0, 0.0, 1.0))


def alignedRotation(normal, yawRadians):
  yaw = mathutils.Quaternion((0, 0, 1), yawRadians)
  return mathutils.Vector((0, 0, 1)).rotation_difference(mathutils.Vector(normal)) @ yaw


def slopeDegrees(normal):
  return math.degrees(math.acos(max(-1.0, min(1.0, normal[2]))))


def withDescendants(sceneObject):
  return [sceneObject] + list(sceneObject.children_recursive)


def landingSurfaces(surfaceObjects, carried):
  """What dressing lands on: surfaceObjects, or else what players stand on; never what is being placed or carried."""
  excluding = {sceneObject.name for sceneObject in carried}
  if surfaceObjects is None:
    return bridgeMeshAccess.PlayerSurfaces(excluding)
  return bridgeMeshAccess.PlayerSurfaces(excluding, [bridgeMeshAccess.requireObject(name) for name in surfaceObjects])


def topOf(carried):
  """The highest point of the meshes and collection instances among objects, in world space."""
  depsgraph = bpy.context.evaluated_depsgraph_get()
  heights = [
    corner.z for sceneObject in carried if sceneObject.type == "MESH" or bridgeMeshAccess.isCollectionInstance(sceneObject)
    for corner in bridgeMeshAccess.worldBoundsCorners(sceneObject, depsgraph)
  ]
  if not heights:
    raise ValueError(f"'{carried[0].name}' and its children have no meshes to cast from above; pass at")
  return max(heights)


def worldHeading(rotation):
  """The turn about the vertical left once a world rotation's lean is taken off (a swing-twist split)."""
  swing = mathutils.Vector((0.0, 0.0, 1.0)).rotation_difference(rotation @ mathutils.Vector((0.0, 0.0, 1.0)))
  return (swing.inverted() @ rotation).to_euler("XYZ").z


def placeOnSurface(objectNames, at, alignToNormal, surfaceObjects, offset):
  if at is not None and len(at) != len(objectNames):
    raise ValueError(f"at has {len(at)} points for {len(objectNames)} objects")
  placing = [bridgeMeshAccess.requireObject(name) for name in objectNames]
  for sceneObject in placing:
    bridgeStructureData.requireNotStructurePart(sceneObject, "placeOnSurface")
  surfaces = landingSurfaces(surfaceObjects, [carried for sceneObject in placing for carried in withDescendants(sceneObject)])
  placements = []
  for index, sceneObject in enumerate(placing):
    bpy.context.view_layer.update()
    origin = sceneObject.matrix_world.translation
    start = mathutils.Vector(at[index]) + up * castLift if at is not None else mathutils.Vector((origin.x, origin.y, topOf(withDescendants(sceneObject)) + castLift))
    footing = surfaces.footingOn(start, maximumCastDistance)
    if footing is None:
      raise ValueError(f"No surface below {bridgeObjects.roundVector(start)} for '{sceneObject.name}'" + ("" if at is not None else ", cast from just above its top"))
    location, normal = footing.point, footing.normal
    _, rotation, scale = sceneObject.matrix_world.decompose()
    if alignToNormal:
      rotation = alignedRotation(normal, worldHeading(rotation))
    sceneObject.matrix_world = mathutils.Matrix.LocRotScale(location + (normal if alignToNormal else up) * offset, rotation, scale)
    bpy.context.view_layer.update()
    placements.append({
      "object": sceneObject.name, "location": bridgeObjects.roundVector(sceneObject.matrix_world.translation), "surface": footing.objectName,
      "normal": bridgeObjects.roundVector(normal), "slopeDegrees": round(slopeDegrees(normal), 2),
    })
  return {"placements": placements}


def linkKitAsset(kitPath, assetName, instanceName, location, rotationDegrees, scale, collection):
  if not os.path.isabs(kitPath) or not os.path.isfile(kitPath):
    raise ValueError(f"Kit '{kitPath}' is not an existing absolute path to a .blend")
  bridgeObjects.requireNewName(instanceName)
  with bpy.data.libraries.load(kitPath, link=True, assets_only=True) as (dataFrom, dataTo):
    if assetName not in dataFrom.collections:
      raise ValueError(f"'{assetName}' is not a collection marked as an asset in {kitPath}; asset collections: {sorted(dataFrom.collections)}")
    dataTo.collections = [assetName]
  linked = dataTo.collections[0]
  instance = bpy.data.objects.new(instanceName, None)
  instance.instance_type = "COLLECTION"
  instance.instance_collection = linked
  instance.location = location
  instance.rotation_euler = [math.radians(angle) for angle in rotationDegrees]
  instance.scale = scale
  bridgeObjects.targetCollection(collection).objects.link(instance)
  bpy.context.view_layer.update()
  return bridgeObjects.describeTransform(instance) | {"asset": assetName, "library": linked.library.filepath}


def markAsset(collectionName):
  collection = bpy.data.collections.get(collectionName)
  if collection is None:
    raise ValueError(f"No collection named '{collectionName}'")
  collection.asset_mark()
  return {"asset": collectionName, "objects": sorted(sceneObject.name for sceneObject in collection.all_objects)}


commands = {
  "markAsset": (markAsset, True),
  "placeOnSurface": (placeOnSurface, True),
  "linkKitAsset": (linkKitAsset, True),
}
