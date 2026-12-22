"""Which cells of a view's ray grid show sky, as short text both the server and Blender read: one hexadecimal number a row."""
import numpy


def packed(cells):
  return {"columns": cells.shape[1], "rows": [f"{int(''.join('1' if cell else '0' for cell in row), 2):x}" for row in cells]}


def unpacked(text):
  return numpy.array([[digit == "1" for digit in f"{int(row, 16):0{text['columns']}b}"] for row in text["rows"]])
