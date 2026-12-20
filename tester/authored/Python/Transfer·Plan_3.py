#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan_3

The sanity checks, which warn and do not refuse: a modification time in the
future or before 1980, and a name that is not UTF-8 or holds a control
character. Each warning names its entry; an entry with nothing odd about it
gets none; a warning does not refuse the plan. The time now is the plan's
Observe's, a test argument, so the check of a future time does not depend on
the clock of the machine the test runs on.
"""

import sys ,os

import Mosaic
import Fixture

Test = Fixture.module("Transfer·Plan_0")
Plan = Fixture.module("Transfer·Plan")

NS = 1_000_000_000
NS_NOW = 1_800_000_000 * NS                    # UTC 2027-01-15, the time now as the test's Observe gives it
NS_FAR = 12_000_000_000 * NS                   # in the year 2350: past what a count of nanoseconds in 64 bits holds,
                                               # and within what ext4 keeps, which stops at the year 2446
NS_ORDINARY = 1_700_000_000 * NS               # UTC 2023-11-14


class ObserveNow(Plan.Observe):
  "answers as the system does, with the time now fixed"
  def time_now_ns(self):
    return NS_NOW

def list__warning(plan):
  return sorted((c.reason ,os.fsdecode(c.entry)) for c in plan.list_caution)

def setup__time(dict_time):
  """A source tree with a directory a and a file in it for each name of
  dict_time, its modification time set to the value given."""
  dict_source = {"a": None}
  for name in dict_time: dict_source["a/" + name] = b"x"
  place ,server ,source ,destination ,ss ,sd = Test.setup(dict_source)
  for name ,ns in dict_time.items():
    os.utime(os.path.join(ss ,"a" ,name) ,ns=(ns ,ns))
  os.utime(os.path.join(ss ,"a") ,ns=(NS_ORDINARY ,NS_ORDINARY))
  return place ,source ,destination ,ss


def test_time_0(io):
  """A time far in the future, one a day and a half ahead, one before 1980,
  one at the zero, one before it, and ordinary ones, which get no warning,
  among them one a few hours ahead, as a clock a little fast gives."""
  place ,source ,destination ,ss = setup__time({
    "far": NS_FAR
    ,"ahead": NS_NOW + 36 * 3600 * NS
    ,"early": 300_000_000 * NS
    ,"zero": 0
    ,"before_zero": -NS
    ,"ordinary": NS_ORDINARY
    ,"a_little_ahead": NS_NOW + 3 * 3600 * NS
    ,"in_1980": Plan.NS__TIME_EARLIEST
  })
  try:
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=ObserveNow())
    dict_detail = {os.fsdecode(c.entry): c.detail for c in plan.list_caution}
    return Fixture.all__logged("test_time_0" ,[
      ("the warnings" ,list__warning(plan) == [
        ("time_early" ,"a/before_zero") ,("time_early" ,"a/early") ,("time_early" ,"a/zero")
        ,("time_future" ,"a/ahead") ,("time_future" ,"a/far")
      ])
      ,("the far time named" ,"UTC 2350-04-07" in dict_detail.get("a/far" ,""))
      ,("not refused" ,not plan.is__refused())
      ,("every item placed" ,len(plan.list_placement) == 1)
    ])
  finally:
    place.close()

def test_name_0(io):
  """A name not UTF-8, and one holding a newline; Chinese, accented and
  ordinary names get no warning."""
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None})
  try:
    dirpa = os.fsencode(os.path.join(ss ,"a"))
    for name in (b"bad\xff" ,b"two\nlines" ,"內部儲存空間".encode() ,"café".encode() ,b"plain"):
      with open(os.path.join(dirpa ,name) ,"wb") as file: file.write(b"x")
      os.utime(os.path.join(dirpa ,name) ,ns=(NS_ORDINARY ,NS_ORDINARY))
    os.utime(dirpa ,ns=(NS_ORDINARY ,NS_ORDINARY))
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=ObserveNow())
    list_found = sorted((c.reason ,c.entry) for c in plan.list_caution)
    return Fixture.all__logged("test_name_0" ,[
      ("the warnings" ,list_found == [("name_control" ,b"a/two\nlines") ,("name_encoding" ,b"a/bad\xff")])
      ,("a record can be written as JSON" ,all(isinstance(c.record()["entry"] ,str) for c in plan.list_caution))
      ,("not refused" ,not plan.is__refused())
    ])
  finally:
    place.close()

def test_with_refusal_0(io):
  """A refused plan still carries its warnings, so a person repairing what
  refused it learns of them too."""
  place ,source ,destination ,ss = setup__time({"far": NS_FAR})
  try:
    observe = Fixture.observe__make(stat={"a/far": {"st_uid": 4321}})
    observe.time_now_ns = lambda: NS_NOW
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=observe)
    return Fixture.all__logged("test_with_refusal_0" ,[
      ("refused" ,plan.is__refused())
      ,("and warned" ,list__warning(plan) == [("time_future" ,"a/far")])
    ])
  finally:
    place.close()

def test_time_text_0(io):
  """A time as a person reads it: an ordinary one, one in the year 4453603,
  as was found on a storage, and one past what the C library can give."""
  return Fixture.all__logged("test_time_text_0" ,[
    ("an ordinary time" ,Plan.time__text(NS_ORDINARY) == "UTC 2023-11-14 22:13:20")
    ,("the year 4453603" ,Plan.time__text(140_480_000_000_000 * NS) == "UTC 4453603-12-26 22:13:20")
    ,("past the C library" ,Plan.time__text((1 << 62) * NS) == f"{1 << 62} seconds from UTC 1970-01-01")
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
