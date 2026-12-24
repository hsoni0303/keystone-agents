"""The school's class lists, as fixed sample data."""

from keystone.tools import tool

CLASSES = [{"class": "3a", "teacher": "Cleo Barth", "children": 21, "on_the_trip": 0},
           {"class": "4a", "teacher": "Ada Winter", "children": 23, "on_the_trip": 0},
           {"class": "4b", "teacher": "Ben Ode", "children": 24, "on_the_trip": 22}]


@tool
def class_lists() -> dict:
    """Each class of the school: its teacher, how many children it has, and how many of them come along on the next
    school trip."""
    return {"rows": CLASSES}
