#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
IdMap_0

An id map: translation each way, ids the map does not carry, maps of
several lines, and maps refused for overlapping or malformed lines.
"""

import sys

import Mosaic
import Fixture
import IdMap


def test_one_line_0(io):
  m = IdMap.IdMap([(5000 ,1500 ,1)])
  return Fixture.all__logged("test_one_line_0" ,[
    ("inside to outside" ,m.outside__of(5000) == 1500)
    ,("outside to inside" ,m.inside__of(1500) == 5000)
    ,("inside not carried" ,m.outside__of(5001) is None)
    ,("outside not carried" ,m.inside__of(1501) is None)
    ,("presented overflow" ,m.outside__presented(0) == 65534)
    ,("presented" ,m.outside__presented(5000) == 1500)
  ])

def test_several_line_0(io):
  m = IdMap.IdMap([(1000 ,2000 ,10) ,(100 ,50 ,5) ,[0 ,0 ,1]])
  return Fixture.all__logged("test_several_line_0" ,[
    ("first of range" ,m.outside__of(1000) == 2000)
    ,("last of range" ,m.outside__of(1009) == 2009)
    ,("past range" ,m.outside__of(1010) is None)
    ,("second line" ,m.outside__of(104) == 54 and m.inside__of(54) == 104)
    ,("third line" ,m.outside__of(0) == 0 and m.inside__of(0) == 0)
    ,("between lines" ,m.inside__of(55) is None and m.inside__of(1999) is None)
    ,("lines given back" ,m.list__line() == [[1000 ,2000 ,10] ,[100 ,50 ,5] ,[0 ,0 ,1]])
  ])

def is__refused(list_line):
  try:
    IdMap.IdMap(list_line)
  except ValueError:
    return True
  return False

def test_refused_0(io):
  return Fixture.all__logged("test_refused_0" ,[
    ("overlap inside" ,is__refused([(10 ,100 ,5) ,(14 ,200 ,1)]))
    ,("overlap outside" ,is__refused([(10 ,100 ,5) ,(20 ,104 ,1)]))
    ,("count zero" ,is__refused([(10 ,100 ,0)]))
    ,("negative" ,is__refused([(-1 ,100 ,1)]))
    ,("past 32 bits" ,is__refused([(4294967295 ,0 ,2)]))
    ,("two fields" ,is__refused([(10 ,100)]))
    ,("adjacent is fine" ,not is__refused([(10 ,100 ,5) ,(15 ,105 ,5)]))
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
