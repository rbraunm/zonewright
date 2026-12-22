"""Sheets of preview renders: the same view before and after a change with what changed between them, views around a subject, review
cameras, and frames along a route; and object names written on a render."""
from pathlib import Path

import numpy
from PIL import Image, ImageDraw, ImageFont

import planDrawing

cellSize = (640, 360)
jpegQuality = 90
gap = 8
labelSize = 18
labelHeight = 26
lineHeight = 22
backgroundColor = (40, 40, 40)
labelColor = (235, 235, 235)
nameColor = (20, 20, 20)
nameSize = 15
markRadius = 3
markColor = (255, 255, 255)
dimShare = 0.35
changeColor = numpy.array([230, 30, 30])


def openRender(path):
  renderPath = Path(path)
  if not renderPath.is_file():
    raise ValueError(f"No render at {path}")
  with Image.open(renderPath) as image:
    return image.convert("RGB")


def wrappedLines(draw, text, font, width):
  """Text broken at spaces into lines no wider than width (a word wider than that keeps a line of its own)."""
  lines = []
  for word in text.split(" "):
    if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= width:
      lines[-1] = f"{lines[-1]} {word}"
    else:
      lines.append(word)
  return lines


def fitted(image):
  """The image scaled to fit a cell, keeping its aspect, centered on the sheet's background."""
  scale = min(cellSize[0] / image.width, cellSize[1] / image.height)
  size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
  cell = Image.new("RGB", cellSize, backgroundColor)
  cell.paste(image.resize(size, Image.Resampling.LANCZOS), ((cellSize[0] - size[0]) // 2, (cellSize[1] - size[1]) // 2))
  return cell


def writeGrid(cells, columns, outputPath, below=None, heading=None):
  """cells: [(image, label)] laid out in rows of `columns`, each fitted to cellSize, labeled under it (wrapped to its width, every row
  as tall as the longest label needs); below, an (image, label) set under the rows at its own size, centered, so its lines and words
  keep their size (a plan with its legend); heading, a caption over the rows wrapped to their width; written as JPEG."""
  rows = -(-len(cells) // columns)
  width, height = cellSize
  font = ImageFont.load_default(size=labelSize)
  measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
  labels = [wrappedLines(measure, label, font, width) for _, label in cells]
  labelArea = labelHeight + lineHeight * (max((len(lines) for lines in labels), default=1) - 1)
  headingLines = [] if heading is None else wrappedLines(measure, heading, font, columns * (width + gap) - gap)
  headingHeight = 0 if heading is None else labelHeight + lineHeight * (len(headingLines) - 1)
  gridHeight = headingHeight + gap + rows * (height + labelArea + gap)
  sheetWidth, sheetHeight = gap + columns * (width + gap), gridHeight
  if below is not None:
    belowLines = wrappedLines(measure, below[1], font, below[0].width)
    sheetWidth = max(sheetWidth, below[0].width + 2 * gap)
    sheetHeight += below[0].height + labelHeight + lineHeight * (len(belowLines) - 1) + gap
  sheet = Image.new("RGB", (sheetWidth, sheetHeight), backgroundColor)
  draw = ImageDraw.Draw(sheet)
  for line, text in enumerate(headingLines):
    draw.text((gap, gap + line * lineHeight), text, fill=labelColor, font=font)
  for index, ((image, _), lines) in enumerate(zip(cells, labels)):
    left = gap + index % columns * (width + gap)
    top = headingHeight + gap + index // columns * (height + labelArea + gap)
    sheet.paste(fitted(image), (left, top))
    for line, text in enumerate(lines):
      draw.text((left, top + height + 2 + line * lineHeight), text, fill=labelColor, font=font)
  if below is not None:
    left = (sheetWidth - below[0].width) // 2
    sheet.paste(below[0].convert("RGB"), (left, gridHeight))
    for line, text in enumerate(belowLines):
      draw.text((left, gridHeight + below[0].height + 2 + line * lineHeight), text, fill=labelColor, font=font)
  sheet.save(outputPath, "JPEG", quality=jpegQuality)
  return {"width": sheet.width, "height": sheet.height}


def writeNames(path, places):
  """Write each object's name by its place on a render ([{object, at: [x, y]}]): a mark on the place and the name just above it,
  moved the least it can to stay clear of the other names and marks."""
  with Image.open(path) as opened:
    image = opened.convert("RGB")
  draw = ImageDraw.Draw(image)
  board = planDrawing.LabelBoard(draw, image.size)
  for place in places:
    x, y = place["at"]
    mark = [x - markRadius, y - markRadius, x + markRadius, y + markRadius]
    draw.ellipse(mark, fill=markColor, outline=nameColor)
    board.avoid(mark)
  for place in places:
    x, y = place["at"]
    board.place((x, y - markRadius - nameSize // 2 - 3), place["object"], nameColor, nameSize)
  image.save(path, "PNG")
