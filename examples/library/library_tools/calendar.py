"""A kind of file of this project's own: a list of dates as an iCalendar file, which calendar apps import."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from pydantic import Field

from keystone.artifacts import ArtifactKind, ArtifactSpec, File, Made, Material, Name, Ref, file_name

STAMP = "%Y%m%dT%H%M%S"


class CalendarSpec(ArtifactSpec):
    """What the model decides: which list, and what its columns mean. The rows themselves come from the list."""

    title: str = Field(description="what the calendar holds, in a few words")
    source: Ref = Field(description="the held list of events, e.g. {p1.rows}")
    name: Name = Field(description="the column with the name of each event")
    starts: Name = Field(description="the column with the time it starts")
    minutes: Name | None = Field(None, description="the column with its length in minutes; none: one hour each")
    place: Name | None = Field(None, description="the column that says where it is")

    details: list[Name] = Field(default_factory=list, description="other columns to write in each event's description")

    def columns(self) -> list[str]:
        return [c for c in (self.name, self.starts, self.minutes, self.place, *self.details) if c]

    def problems(self, material: Material) -> Iterable[tuple[str, str]]:
        """What goes back to the model. `grid` refuses a column the list does not have by itself."""
        starts = material.grid(self.source, self.columns()).column(self.starts)
        if starts is None or starts.unit != "datetime":
            yield "starts", f"'{self.starts}' holds no times: name the column that says when each event starts"


class Calendar(ArtifactKind):
    name = "calendar"
    about = "events or appointments with their times as a calendar file (.ics) that calendar apps import"
    spec = CalendarSpec

    def make(self, spec: CalendarSpec, material: Material) -> Made:
        grid = material.grid(spec.source, spec.columns(), sort=spec.starts)
        labels = {c.key: c.label for c in grid.columns}
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//City Library//Events//EN"]
        for number, (row, shown) in enumerate(zip(grid.rows, grid.shown, strict=True)):
            readable = dict(zip(labels, shown, strict=True))
            starts = datetime.fromisoformat(str(row[spec.starts]))
            ends = starts + timedelta(minutes=float(row[spec.minutes]) if spec.minutes else 60)
            lines += ["BEGIN:VEVENT", f"UID:{starts:{STAMP}}-{number}@city-library.example",
                      f"DTSTAMP:{datetime.now(UTC):{STAMP}}Z", f"DTSTART:{starts:{STAMP}}", f"DTEND:{ends:{STAMP}}",
                      f"SUMMARY:{_escaped(row[spec.name])}"]
            lines += [f"LOCATION:{_escaped(row[spec.place])}"] if spec.place else []
            about = "\n".join(f"{labels[c]}: {readable[c]}" for c in spec.details)
            lines += [f"DESCRIPTION:{_escaped(about)}"] if about else []
            lines.append("END:VEVENT")
        data = "\r\n".join([*lines, "END:VCALENDAR", ""]).encode()
        return Made(spec.title, [File(file_name(spec.title, "ics"), data)], record={"events": len(grid.rows)})


def _escaped(text: object) -> str:
    return "".join(f"\\{c}" if c in "\\;," else c for c in str(text)).replace("\n", "\\n")
