# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
IdMap

A mount's translation between inside ids, as stored on disk in the store,
and outside ids, as presented through the mount. A map is given as lines of
inside, outside and count, as an idmapped mount's map is: the line
(1000 ,2000 ,10) carries inside 1000 to 1009 to outside 2000 to 2009.

An id the map does not carry translates to None. Presented through the
mount, an inside id the map does not carry is the overflow id, 65534.
"""

ID_OVERFLOW = 65534
ID_LIMIT = 1 << 32


class IdMap:

  def __init__(self ,list_line):
    """list_line: (inside ,outside ,count) lines. Raises ValueError when a
    line is malformed, or when two lines overlap on either side."""
    self.list_line = []
    for line in list_line:
      if len(line) != 3:
        raise ValueError(f"an id map line is inside, outside, count; given {line!r}")
      inside ,outside ,count = (int(x) for x in line)
      if count < 1 or inside < 0 or outside < 0 or inside + count > ID_LIMIT or outside + count > ID_LIMIT:
        raise ValueError(f"id map line out of range: {inside} {outside} {count}")
      self.list_line.append((inside ,outside ,count))
    for side in (0 ,1):
      list_range = sorted((line[side] ,line[side] + line[2]) for line in self.list_line)
      for (a_start ,a_end) ,(b_start ,b_end) in zip(list_range ,list_range[1:]):
        if b_start < a_end:
          raise ValueError(f"id map lines overlap on the {('inside' ,'outside')[side]} side at {b_start}")

  def outside__of(self ,inside):
    """The outside id of inside, or None when the map does not carry it."""
    for start ,outside ,count in self.list_line:
      if start <= inside < start + count: return outside + (inside - start)
    return None

  def inside__of(self ,outside):
    """The inside id of outside, or None when the map does not carry it."""
    for inside ,start ,count in self.list_line:
      if start <= outside < start + count: return inside + (outside - start)
    return None

  def outside__presented(self ,inside):
    """The id presented through the mount for inside: its outside id, or the overflow id."""
    outside = self.outside__of(inside)
    return ID_OVERFLOW if outside is None else outside

  def list__line(self):
    return [list(line) for line in self.list_line]
