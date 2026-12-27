"""Blender-side command handlers, independent of the loop that delivers them. Runs under Blender's Python."""
import contextlib
import io
import json
import math
import os
import re

import bpy

import bridgeArrangement
import bridgeAuthoring
import bridgeBoundaries
import bridgeCaves
import bridgeCliffs
import bridgeDressing
import bridgeEntries
import bridgeEnvironment
import bridgeExportChecks
import bridgeFrontages
import bridgeGrading
import bridgeHousing
import bridgeKits
import bridgeLane
import bridgeLedges
import bridgeModelViews
import bridgePasses
import bridgePlanting
import bridgePockets
import bridgePrefabs
import bridgeReview
import bridgeReviewGuides
import bridgeModels
import bridgeObjects
import bridgeShade
import bridgeShaping
import bridgeSketch
import bridgeStreets
import bridgeSpans  # registers its kinds with bridgeStructures
import bridgeStructures
import bridgeSplit
import bridgeSweep
import bridgeSwim
import bridgeSurfacing
import bridgeViews
import bridgeWalls  # registers its kind with bridgeStructures
import bridgeWater
import eqClientZones
import eqgFiles
import playerScale
import serverRows
import skyDrawing
from bridgeState import requireNoUnsavedChanges, state

zonePropertyName = "zonewrightZone"
zonePropertyKeys = (
  "ambientColor", "specialAmbientColor", "bounceColor", "sunColor", "sunAzimuthDegrees", "sunElevationDegrees", "fogColor", "fogStart", "fogEnd",
  "fogDensity", "fogOn", "minClip", "maxClip", "newEngineZone", "sky", "safePoint", "underworld", "shortName", "zoneId", "longName", "timeType",
  "entryGate", "serverTemplate", "builtFor", "eqstrID",
)
# The client raises a lower minimum clip to this (eqgame 0x4c9ee6).
clientMinimumClip = 50.0
fileImageSources = ("FILE", "SEQUENCE", "TILED")
# The tooling root as every machine places it (toolingStatus.resolveToolingRoot), in an image's stored path.
toolingRootInPath = re.compile(r"^.*\\AppData\\Local\\zonewright\\", re.IGNORECASE)


def runPython(code):
  state.namespace.pop("result", None)
  state.unsavedChanges = True
  output = io.StringIO()
  with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
    exec(compile(code, "<runPython>", "exec"), state.namespace)
  result = state.namespace.get("result")
  try:
    json.dumps(result)
  except TypeError as error:
    raise TypeError(f"result is not JSON-serializable: {error}") from error
  return {"output": output.getvalue(), "result": result}


def newFile(discardUnsavedChanges):
  requireNoUnsavedChanges(discardUnsavedChanges, "start a new file")
  bpy.ops.wm.read_homefile(use_empty=True)
  state.unsavedChanges = False
  state.resetNamespace()
  return getStatus()


def openFile(path, discardUnsavedChanges):
  if not os.path.isabs(path) or not path.lower().endswith(".blend"):
    raise ValueError(f"'{path}' is not an absolute path to a .blend file")
  if not os.path.isfile(path):
    raise ValueError(f"'{path}' does not exist")
  requireNoUnsavedChanges(discardUnsavedChanges, f"open {path}")
  bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
  state.unsavedChanges = False
  state.resetNamespace()
  return getStatus()


def imageFile(image):
  return os.path.normpath(bpy.path.abspath(image.filepath, library=image.library))


def relinkToolingImages(toolingRoot):
  """Point every image kept under a tooling root, whichever machine's the file was saved on, at the same file under this one."""
  relinked = []
  for image in bpy.data.images:
    if image.source not in fileImageSources or image.packed_file is not None:
      continue
    stored = imageFile(image)
    root = toolingRootInPath.match(stored)
    if root is None:
      continue
    path = os.path.join(toolingRoot, stored[root.end():])
    if os.path.normcase(path) == os.path.normcase(stored):
      continue
    image.filepath = path
    image.reload()
    relinked.append(image.name)
    # A linked image's path is saved in its own library, so moving it leaves this file as it was.
    if image.library is None:
      state.unsavedChanges = True
  return {"relinked": sorted(relinked)}


def missingImages():
  return {"missing": sorted(({"image": image.name, "file": imageFile(image)} for image in bpy.data.images
    if image.users > 0 and image.source in fileImageSources and image.packed_file is None and not os.path.isfile(imageFile(image))),
    key=lambda entry: entry["image"])}


def externalFileProblems(targetPath):
  """Every texture and library must be a separate file on the .blend's drive, so it can be stored as a relative path."""
  targetDrive = os.path.splitdrive(os.path.abspath(targetPath))[0].lower()
  problems = []
  for image in bpy.data.images:
    # Images nothing uses (such as the scale figure's textures between renders) are not written to the file.
    if image.users == 0:
      continue
    if image.packed_file is not None:
      problems.append(f"image '{image.name}' is packed into the .blend")
      continue
    if image.source == "GENERATED":
      problems.append(f"image '{image.name}' is generated in memory; save it to a file first")
      continue
    if image.source not in fileImageSources:
      continue
    if image.library is not None:
      # A linked image's path is relative to its own library and saved there, not in this file.
      linkedPath = os.path.abspath(bpy.path.abspath(image.filepath, library=image.library))
      if not os.path.isfile(linkedPath):
        problems.append(f"image '{image.name}' linked from '{image.library.name}' file '{linkedPath}' does not exist")
      continue
    imagePath = os.path.abspath(bpy.path.abspath(image.filepath))
    if not os.path.isfile(imagePath):
      problems.append(f"image '{image.name}' file '{imagePath}' does not exist")
    elif os.path.splitdrive(imagePath)[0].lower() != targetDrive:
      problems.append(f"image '{image.name}' file '{imagePath}' is on another drive and cannot be a relative path")
  for library in bpy.data.libraries:
    libraryPath = os.path.abspath(bpy.path.abspath(library.filepath))
    if library.packed_file is not None or os.path.splitdrive(libraryPath)[0].lower() != targetDrive:
      problems.append(f"library '{library.name}' must be an unpacked file on the .blend's drive")
  return problems


def saveFile(path, replaceExisting):
  targetPath = path if path is not None else bpy.data.filepath
  if not targetPath:
    raise ValueError("The open file has never been saved; pass a path")
  if not os.path.isabs(targetPath) or not targetPath.lower().endswith(".blend"):
    raise ValueError(f"'{targetPath}' is not an absolute path to a .blend file")
  openPath = bpy.data.filepath
  if os.path.exists(targetPath) and not (openPath and os.path.normcase(os.path.abspath(openPath)) == os.path.normcase(os.path.abspath(targetPath))) and not replaceExisting:
    raise ValueError(f"'{targetPath}' already holds a file other than the open one; pass replaceExisting true to write over it")
  if not os.path.isdir(os.path.dirname(targetPath)):
    raise ValueError(f"folder '{os.path.dirname(targetPath)}' does not exist")
  problems = externalFileProblems(targetPath)
  if problems:
    raise ValueError("Cannot save: " + "; ".join(problems))
  bpy.ops.wm.save_as_mainfile(filepath=targetPath, relative_remap=True)
  bpy.ops.file.make_paths_relative()
  bpy.ops.wm.save_mainfile()
  absolutePaths = [image.filepath for image in bpy.data.images if image.source in fileImageSources and image.library is None and not image.filepath.startswith("//")]
  if absolutePaths:
    raise RuntimeError(f"Saved, but these image paths are still absolute: {absolutePaths}")
  state.unsavedChanges = False
  return getStatus()


def getStatus():
  return {"filePath": bpy.data.filepath or None, "unsavedChanges": state.unsavedChanges, "scene": bpy.context.scene.name}


def roundVector(vector, digits=2):
  return [round(float(component), digits) for component in vector]


def materialTextures(material):
  if material is None or material.node_tree is None:
    return []
  return sorted({node.image.name for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image is not None})


def readZoneProperties(scene):
  stored = scene.get(zonePropertyName)
  return stored.to_dict() if stored is not None else {}


def getSceneSummary(objectLimit):
  scene = bpy.context.scene
  depsgraph = bpy.context.evaluated_depsgraph_get()
  objects = []
  totalTriangles = 0
  for sceneObject in sorted(scene.objects, key=lambda candidate: candidate.name):
    triangles = None
    if sceneObject.type == "MESH":
      evaluated = sceneObject.evaluated_get(depsgraph)
      mesh = evaluated.to_mesh()
      mesh.calc_loop_triangles()
      triangles = len(mesh.loop_triangles)
      evaluated.to_mesh_clear()
      totalTriangles += triangles
    objects.append({
      "name": sceneObject.name,
      "type": sceneObject.type,
      "collections": [collection.name for collection in sceneObject.users_collection],
      "location": roundVector(sceneObject.matrix_world.translation),
      "dimensions": bridgeObjects.objectDimensions(sceneObject),
      "triangles": triangles,
      "materials": [slot.material.name if slot.material else None for slot in sceneObject.material_slots],
      "hiddenInRender": sceneObject.hide_render,
    })
  return {
    "status": getStatus(),
    "zoneProperties": readZoneProperties(scene),
    "objectCount": len(objects),
    "triangleCount": totalTriangles,
    "objects": objects[:objectLimit],
    "objectsOmitted": max(0, len(objects) - objectLimit),
    "collections": sorted(collection.name for collection in bpy.data.collections),
    "cameras": sorted(sceneObject.name for sceneObject in scene.objects if sceneObject.type == "CAMERA"),
    "materials": [{"name": material.name, "textures": materialTextures(material)} for material in sorted(bpy.data.materials, key=lambda candidate: candidate.name)],
    "libraries": [{"name": library.name, "filePath": library.filepath} for library in sorted(bpy.data.libraries, key=lambda candidate: candidate.name)],
    "images": [{
      "name": image.name,
      "source": image.source,
      "filePath": image.filepath or None,
      "size": list(image.size),
      "packed": image.packed_file is not None,
    } for image in sorted(bpy.data.images, key=lambda candidate: candidate.name)],
  }


def validateColor(name, color):
  if not isinstance(color, list) or len(color) != 3 or not all(isinstance(component, (int, float)) and 0 <= component <= 1 for component in color):
    raise ValueError(f"{name} must be three numbers from 0 to 1, got {color!r}")


def drawsSky(zone):
  return zone.get("sky", skyDrawing.noSky) != skyDrawing.noSky


def isFiniteNumber(value):
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validatePlayerValues(zone):
  """The safe point [x, y, z, headingDegrees] where players arrive (heading 0 = +Y, clockwise) and the underworld height below it,
  under which the client puts a falling player back."""
  if "safePoint" in zone:
    point = zone["safePoint"]
    if not isinstance(point, list) or len(point) != 4 or not all(isFiniteNumber(value) for value in point):
      raise ValueError(f"safePoint is [x, y, z, headingDegrees], got {point!r}")
    if not 0 <= point[3] < 360:
      raise ValueError(f"safePoint's headingDegrees runs from 0 up to 360, got {point[3]}")
  if "underworld" in zone and not isFiniteNumber(zone["underworld"]):
    raise ValueError(f"underworld is a height, got {zone['underworld']!r}")
  if "safePoint" in zone and "underworld" in zone and zone["underworld"] >= zone["safePoint"][2]:
    raise ValueError(f"underworld {zone['underworld']} must lie below the safe point's height {zone['safePoint'][2]}")


def validateServerRowValues(zone, clientZones, clientString=None):
  """The zone row's identity and gate (docs/serverFiles.md, Zone row): shortName, zoneId, longName, timeType, entryGate, and
  serverTemplate, and the eqstrID the client's entry for a new zone names; given clientZones (short name to id, the zones the client
  registers), that the client registers neither the short name under another id nor the id under another short name, does register
  the template, another zone than this one, and that an id it does not register is a new zone's, above 786; given clientString
  ({id, text}: eqstr_us.txt's string under the zone's eqstrID, text None where it has none), that the string is the long name."""
  if "shortName" in zone and not (isinstance(zone["shortName"], str) and eqgFiles.zoneNamePattern.match(zone["shortName"])):
    raise ValueError(f"shortName is {eqgFiles.zoneNameRule}, got {zone['shortName']!r}")
  if "zoneId" in zone:
    zoneID = zone["zoneId"]
    if isinstance(zoneID, bool) or not isinstance(zoneID, int) or not 1 <= zoneID <= eqClientZones.highestZoneID or zoneID == eqClientZones.runtimeZoneID:
      raise ValueError(
        f"zoneId is the zone's id, 1 to {eqClientZones.highestZoneID} (the client's AddZone takes no other) but not"
        f" {eqClientZones.runtimeZoneID} (the client's run-time zone), got {zoneID!r}"
      )
  if "longName" in zone and not (isinstance(zone["longName"], str) and serverRows.longNamePattern.match(zone["longName"])):
    raise ValueError(f"longName is {serverRows.longNameRule}, got {zone['longName']!r}")
  if "timeType" in zone and zone["timeType"] not in serverRows.timeTypes:
    raise ValueError(f"timeType is one of {list(serverRows.timeTypes)}, got {zone['timeType']!r}")
  if "entryGate" in zone:
    serverRows.entryGateColumns(zone["entryGate"])
  if "serverTemplate" in zone:
    if not (isinstance(zone["serverTemplate"], str) and eqgFiles.zoneNamePattern.match(zone["serverTemplate"])):
      raise ValueError(f"serverTemplate is a zone's short name, {eqgFiles.zoneNameRule}, got {zone['serverTemplate']!r}")
    if zone["serverTemplate"] == zone.get("shortName"):
      raise ValueError(f"serverTemplate is another zone whose row a new zone row copies its other columns from, not this zone's own '{zone['shortName']}'")
  if "eqstrID" in zone:
    stringID = zone["eqstrID"]
    if isinstance(stringID, bool) or not isinstance(stringID, int) or not 1 <= stringID <= eqClientZones.highestStringID:
      raise ValueError(f"eqstrID is the id of the client string holding the zone's long name, 1 to {eqClientZones.highestStringID}, got {stringID!r}")
  if clientString is not None and clientString["text"] is not None and clientString["text"] != zone.get("longName"):
    raise ValueError(
      f"The client's {eqClientZones.stringsName} holds '{clientString['text']}' under {clientString['id']}, not the long name"
      f" {zone.get('longName')!r}: choose an eqstrID it does not hold, whose line the client's entry adds"
    )
  if clientZones is None:
    return
  registeredIDs = {zoneID: name for name, zoneID in clientZones.items()}
  shortName, zoneID = zone.get("shortName"), zone.get("zoneId")
  if shortName in clientZones and zoneID is not None and clientZones[shortName] != zoneID:
    raise ValueError(f"The client registers '{shortName}' under id {clientZones[shortName]}, not {zoneID}: its files load by that id")
  if zoneID in registeredIDs and shortName is not None and registeredIDs[zoneID] != shortName:
    raise ValueError(f"The client registers id {zoneID} to '{registeredIDs[zoneID]}', not '{shortName}': it would load that zone's files")
  if "serverTemplate" in zone and zone["serverTemplate"] not in clientZones:
    raise ValueError(f"serverTemplate '{zone['serverTemplate']}' is not a zone the client registers; name a zone whose row the server holds")
  if zoneID is not None and zoneID not in registeredIDs and zoneID < eqClientZones.lowestNewZoneID:
    raise ValueError(
      f"zoneId {zoneID} is no zone the client registers, so it is a new zone's, which EQEmu's new-zone process puts above 786:"
      f" {eqClientZones.lowestNewZoneID} to {eqClientZones.highestZoneID} but not {eqClientZones.runtimeZoneID}"
    )


def setZoneProperties(updates, clientZones=None, clientString=None):
  """Store zone properties. A sky supplies the light and the fog color, so setting one drops those that were set by hand, and they
  cannot be set while it stays; sky "none" (skyDrawing.noSky) states the zone draws none. Setting shortName, zoneId, or serverTemplate
  needs clientZones, the zones the client registers (short name to id)."""
  unknownKeys = sorted(set(updates) - set(zonePropertyKeys))
  if unknownKeys:
    raise ValueError(f"Unknown zone properties {unknownKeys}; known: {list(zonePropertyKeys)}")
  if clientZones is None and set(updates) & set(eqClientZones.checkedZoneProperties):
    raise ValueError(f"Setting {sorted(set(updates) & set(eqClientZones.checkedZoneProperties))} needs the zones the client registers (clientZones)")
  zone = readZoneProperties(bpy.context.scene) | updates
  replaced = []
  if drawsSky(zone):
    skyDrawing.validateSky(zone["sky"])
    supplied = sorted(set(updates) & set(skyDrawing.suppliedZoneKeys))
    if supplied:
      raise ValueError(f"The zone's sky supplies {supplied}; state that it draws none (sky \"none\") to set them by hand")
    replaced = sorted(set(zone) & set(skyDrawing.suppliedZoneKeys))
    for key in replaced:
      del zone[key]
  for colorKey in ("ambientColor", "specialAmbientColor", "bounceColor", "sunColor", "fogColor"):
    if colorKey in zone:
      validateColor(colorKey, zone[colorKey])
  if "fogStart" in zone and zone["fogStart"] < 0:
    raise ValueError(f"fogStart must be at least 0, got {zone['fogStart']}")
  if "fogStart" in zone and "fogEnd" in zone and zone["fogEnd"] <= zone["fogStart"]:
    raise ValueError(f"fogEnd {zone['fogEnd']} must be greater than fogStart {zone['fogStart']}")
  if "sunElevationDegrees" in zone and not -90 <= zone["sunElevationDegrees"] <= 90:
    raise ValueError(f"sunElevationDegrees must be in [-90, 90], got {zone['sunElevationDegrees']}")
  if "fogDensity" in zone and zone["fogDensity"] < 0:
    raise ValueError(f"fogDensity must be at least 0, got {zone['fogDensity']}")
  if "fogOn" in zone and not isinstance(zone["fogOn"], bool):
    raise ValueError(f"fogOn must be true or false, got {zone['fogOn']!r}")
  if "minClip" in zone and zone["minClip"] < clientMinimumClip:
    raise ValueError(f"minClip must be at least {clientMinimumClip:g}, as the client raises any lower one to it; got {zone['minClip']}")
  if "minClip" in zone and "maxClip" in zone and zone["maxClip"] <= zone["minClip"]:
    raise ValueError(f"maxClip {zone['maxClip']} must be greater than minClip {zone['minClip']}")
  if "maxClip" in zone and "fogStart" in zone and zone["maxClip"] <= zone["fogStart"]:
    raise ValueError(f"maxClip {zone['maxClip']} must be greater than fogStart {zone['fogStart']}: nothing would be drawn far enough to fog")
  if "newEngineZone" in zone and not isinstance(zone["newEngineZone"], bool):
    raise ValueError(f"newEngineZone must be true or false, got {zone['newEngineZone']!r}")
  validateServerRowValues(zone, clientZones, clientString)
  validatePlayerValues(zone)
  if "builtFor" in updates:
    zone["builtFor"] = list(playerScale.checkedGroupNames(updates["builtFor"]))
  bpy.context.scene[zonePropertyName] = zone
  return {"zone": readZoneProperties(bpy.context.scene), "replacedBySky": replaced}


def getZoneProperties():
  return readZoneProperties(bpy.context.scene)


def previewZone(sky):
  """The zone's properties for a preview, with what its sky supplies: the server resolves the stored sky against the client's files
  and passes its state (eqSky.skyState)."""
  zone = readZoneProperties(bpy.context.scene)
  if drawsSky(zone) != (sky is not None):
    raise ValueError("The zone's sky and the sky state passed for it disagree")
  return zone | sky["environment"] if sky is not None else zone


def renderView(
  view, outputPath, figureModel, shading, bandHeight, guides, sky, swimVolumes, labels, emitters, frame=None, liquidTime=None, carriedLight=None,
  viewerSpecialAmbient=None, laneTint=None, exportedOnly=False, figureOn=None, keptNames=(), normalMaps=False, unlit=False,
):
  """A view rendered; viewerSpecialAmbient, the special ambient the client gives the view's character where it stands, replaces the
  zone's own specialAmbientColor when given; laneTint tints where the lane reached floor; exportedOnly leaves out of the render what
  export leaves out but keptNames, figureOn stands the scale figure where given, normalMaps lights materials by their normal maps, and
  unlit draws the slope shading flat for a plan's slope layer
  (bridgeViews.renderView)."""
  zone = previewZone(sky) | ({} if viewerSpecialAmbient is None else {"specialAmbientColor": viewerSpecialAmbient})
  return bridgeViews.renderView(
    bpy.context.scene, zone, sky, view, outputPath, figureModel, shading, bandHeight, guides, swimVolumes, labels, emitters, frame, liquidTime, carriedLight,
    laneTint, exportedOnly, figureOn, keptNames, normalMaps, unlit,
  )


def viewPose(view, figureModel, sky):
  return bridgeViews.viewPose(bpy.context.scene, previewZone(sky), view, figureModel)


def pick(view, pixel, sky):
  return bridgeViews.pick(bpy.context.scene, previewZone(sky), view, pixel)


def renderPasses(view, outputFolder, passNames, sky, frame=None, carriedLight=None, exportedOnly=False, keptNames=()):
  return bridgeViews.renderPasses(bpy.context.scene, previewZone(sky), view, outputFolder, passNames, frame, carriedLight, exportedOnly, keptNames)


def renderViews(views, outputPaths, sky, emitters, facts=True, size=None):
  return bridgeSweep.renderViews(views, outputPaths, previewZone(sky), sky, emitters, facts, size)


commands = {
  "runPython": (runPython, False),
  "newFile": (newFile, False),
  "openFile": (openFile, False),
  "relinkToolingImages": (relinkToolingImages, False),
  "missingImages": (missingImages, False),
  "saveFile": (saveFile, False),
  "getStatus": (getStatus, False),
  "getSceneSummary": (getSceneSummary, False),
  "setZoneProperties": (setZoneProperties, True),
  "getZoneProperties": (getZoneProperties, False),
  "renderView": (renderView, False),
  "renderViews": (renderViews, False),
  "chooseEyes": (bridgeSweep.chooseEyes, False),
  "standEyes": (bridgeSweep.standEyes, False),
  "viewPose": (viewPose, False),
  "pick": (pick, False),
  "renderPasses": (renderPasses, False),
  "renderModelThumbnails": (bridgeViews.renderModelThumbnails, False),
} | bridgeObjects.commands | bridgeSplit.commands | bridgeShaping.commands | bridgeSurfacing.commands | bridgeDressing.commands | bridgeModels.commands | bridgeExportChecks.commands | bridgePasses.commands | bridgeEnvironment.commands | bridgeReview.commands | bridgeReviewGuides.commands | bridgeAuthoring.commands | bridgeWater.commands | bridgeHousing.commands | bridgeGrading.commands | bridgeSketch.commands | bridgeSwim.commands | bridgeArrangement.commands | bridgeBoundaries.commands | bridgeCaves.commands | bridgeKits.commands | bridgeStructures.commands | bridgePrefabs.commands | bridgeEntries.commands | bridgeLane.commands | bridgeModelViews.commands | bridgeCliffs.commands | bridgeFrontages.commands | bridgeLedges.commands | bridgePlanting.commands | bridgePockets.commands | bridgeShade.commands | bridgeStreets.commands


def dispatch(command, arguments):
  """Run a command with keyword arguments; commands that change the scene mark it unsaved."""
  if command not in commands:
    raise ValueError(f"Unknown bridge command '{command}'")
  handler, changesScene = commands[command]
  result = handler(**arguments)
  if changesScene:
    state.unsavedChanges = True
  return result
