#!/usr/bin/env python3
"""Write strings.json and translations/en.json (setup and Configure share step text)."""
import json
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "custom_components" / "leave_for_train"

HELPERS_DATA = {
    "arrive_by_entity": "Arrive-by helper (instead of the built-in time)",
    "active_entity": "On/off helper (instead of the built-in switch)",
}
HELPERS_DESC = {
    "arrive_by_entity": "Optional. A Date and/or time helper you already have. Leave empty to use the route's own Arrive by time.",
    "active_entity": "Optional. A Toggle helper you already have. Leave empty to use the route's own Active switch.",
}
LINE_HELP = ("Type to search, e.g. 'Bedford Av'. Lines are optional: leave empty and the "
             "lines that stop at both stations are used.")

SHARED_STEPS = {
    "add_walk": {
        "title": "Walk",
        "data": {"minutes": "Minutes", "label": "Label"},
        "data_description": {"label": "Shown in the step list, e.g. walk or transfer."},
    },
    "add_fixed": {
        "title": "Fixed time",
        "description": "Anything without live data: AirTrain, shuttle bus, security...",
        "data": {"label": "Label", "minutes": "Minutes"},
    },
    "add_ride": {
        "title": "Subway ride",
        "description": "Where do you get on and off? Direction is worked out from live data.\n\n{problem}",
        "data": {"from": "Get on at", "to": "Get off at", "lines": "Lines (optional)"},
        "data_description": {
            "from": LINE_HELP,
            "lines": "Pick some to limit the ride to those lines (e.g. only E, not F). Any of them may be used.",
        },
    },
    "type_route": {
        "title": "Type the route",
        "description": (
            "Steps in order, separated by ; or new lines:\n"
            "- a ride: `LINES FROM > TO`, lines optional, e.g. `L Bedford Av > 14 St-Union Sq`\n"
            "- anything else: `LABEL MINUTES`, e.g. `walk 4` or `bus 10`\n\n"
            "Example: `walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 20`\n\n"
            "This replaces all current steps.\n\n{problem}"
        ),
        "data": {"route": "Route"},
    },
}
MENU = {
    "add_walk": "Add a walk",
    "add_ride": "Add a subway ride",
    "add_fixed": "Add a fixed time (AirTrain, bus, wait...)",
    "type_route": "Type the whole route instead",
}
ERRORS = {"entity_not_found": "That entity doesn't exist."}
ABORT = {"invalid_route": "That route isn't valid: it needs at least one subway ride."}

strings = {
    "config": {
        "step": {
            "user": {
                "title": "New route",
                "description": "Name the route (e.g. JFK); its sensors are named after it, e.g. sensor.leave_jfk_time. "
                               "The route gets its own Arrive by time and Active switch, which you can change any time.",
                "data": {
                    "name": "Route name",
                    "arrive_by_time": "Arrive by",
                    "buffer_min": "Buffer: arrive this many minutes early",
                },
                "data_description": {
                    "arrive_by_time": "When you must be there. Change it later on the route's device page or a dashboard.",
                },
                "sections": {
                    SECTION: {
                        "name": "Advanced: use helpers you already have",
                        "data": HELPERS_DATA,
                        "data_description": HELPERS_DESC,
                    }
                    for SECTION in ["own_helpers"]
                },
            },
            "legs": {
                "title": "Route steps",
                "description": "From your door to the destination, in order:\n\n{legs}",
                "menu_options": {**MENU, "remove_last": "Remove the last step", "finish": "Finish"},
            },
            **SHARED_STEPS,
        },
        "error": ERRORS,
        "abort": {**ABORT, "already_configured": "A route with this name already exists."},
    },
    "options": {
        "step": {
            "steps": {
                "title": "Edit route",
                "description": "Steps, in order:\n\n{legs}\n\nChanges are kept when you choose **Save**.",
                "menu_options": {
                    "edit_step": "Change, move or delete a step",
                    **MENU,
                    "settings": "Buffer and helpers",
                    "save": "Save",
                },
            },
            "edit_step": {
                "title": "Change a step",
                "data": {"step": "Step", "action": "What to do"},
            },
            "insert": {
                "title": "Insert a step",
                "menu_options": {k: v for k, v in MENU.items() if k != "type_route"},
            },
            "settings": {
                "title": "Buffer and helpers",
                "data": {"buffer_min": "Buffer: arrive this many minutes early", **HELPERS_DATA},
                "data_description": HELPERS_DESC,
            },
            **SHARED_STEPS,
        },
        "error": ERRORS,
        "abort": ABORT,
    },
    "selector": {
        "step_action": {
            "options": {
                "edit": "Change it",
                "move_up": "Move up",
                "move_down": "Move down",
                "insert_before": "Insert a new step before it",
                "insert_after": "Insert a new step after it",
                "delete": "Delete it",
            }
        }
    },
}

text = json.dumps(strings, indent=2, ensure_ascii=False) + "\n"
(PKG / "strings.json").write_text(text)
(PKG / "translations" / "en.json").write_text(text)
print("wrote strings.json and translations/en.json")
