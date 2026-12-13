"""Shared data types. Every part type produces these, so the GUI and CSV code never change."""
from dataclasses import dataclass, field

OK = "ok"            # found in the datasheet by a fixed rule
CHECK = "check"      # uncertain: a person has to decide
MISSING = "missing"  # not found
NA = "na"            # does not apply to this part
USER = "user"        # chosen or typed by a person


@dataclass
class Source:
    page: int
    where: str
    quote: str
    boxes: list = field(default_factory=list)
    section: str = ""

    def __str__(self):
        section = f'section "{self.section}", ' if self.section else ""
        return f'p.{self.page}, {section}{self.where}: "{self.quote}"'


@dataclass
class Candidate:
    value: str
    why: str


@dataclass
class Field:
    key: str
    label: str
    value: str = ""
    status: str = MISSING
    how: str = ""
    sources: list = field(default_factory=list)
    candidates: list = field(default_factory=list)
    detail: str = ""        # shown on screen only, such as a jumper's rated current


@dataclass
class Result:
    part_number: str
    manufacturer: str
    part_type: str
    fields: list
    notes: list = field(default_factory=list)   # warnings about the document itself
    revision: str = ""
    datasheet: str = ""

    def get(self, key):
        return next(f for f in self.fields if f.key == key)

    @property
    def open_fields(self):
        return [f for f in self.fields if f.status in (CHECK, MISSING)]
