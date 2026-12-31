"""What you need to get out at each exit: things to bring or leave at home, a lever, a flare, luck.

tarkov.dev only knows what you hand over (a note, a map, money). The rest comes from the Extractions tables of the
Escape from Tarkov Wiki, by hand, checked in December 2026. An exit that is not in here only asks you to walk there."""
from dataclasses import dataclass

FREE, DO, BRING, LUCK, TRANSIT = range(5)       # how much an exit asks. The route takes the easiest kind that there is
FLARES = ("RSP-30 reactive signal cartridge (Green)", "26x75mm flare cartridge (Green)")


@dataclass(frozen=True)
class Rule:
    kind: int = FREE
    tag: str = ""           # behind its name on the map
    text: str = ""          # what to do or know
    items: tuple = ()       # names of what to bring, a tuple in it: one of these is enough
    leave: str = ""         # what you may not wear
    sure: bool = False      # whether it is open as soon as your list of extracts shows it as open


ROPE = Rule(BRING, "ice pick, no armor vest", items=("Red Rebel ice pick", "Paracord"), leave="armor vest")
FLARE = Rule(BRING, "", "Fire a green flare high into the sky from inside the flare area. One is enough for your group.", (FLARES,))
SMOKE = Rule(LUCK, "not always open", "Not open in every raid: only when a green flare burns there.", sure=True)
CO_OP = Rule(LUCK, "", "Only together with a player Scav.")
CAR = Rule(LUCK, "", "It leaves once, with at most 4 players. The price depends on your Scav karma.")
NO_WIKI = Rule(LUCK, "check your list", "The wiki does not have this exit for PMCs. Only count on it when your list of extracts shows it.", sure=True)
DOOR = lambda key: Rule(BRING, "key", items=(key,))
power = lambda room: Rule(DO, "power", f"Restore the power in the basement first, {room}.")

RULES = {
    "Factory": {"Cellars": DOOR("Factory emergency exit key"), "Med Tent Gate": DOOR("Factory emergency exit key")},
    "Customs": {"ZB-1013": Rule(BRING, "lever and key", "Pull the lever in warehouse 4 at the crane yard first.", ("ZB-1013 key",)),
                "Old Gas Station": SMOKE},
    "Woods": {"RUAF Gate": SMOKE, "ZB-014": SMOKE, "ZB-016": SMOKE},
    "Lighthouse": {"Mountain Pass": ROPE, "Armored Train": Rule(
        LUCK, "", "The train comes when 20 to 15 minutes are left and stays for 7 minutes.")},
    "Shoreline": {"Climber's Trail": ROPE, "Cliff Descent": ROPE, "Pier Boat": SMOKE, "Rock Passage": NO_WIKI, "CCP Temporary": NO_WIKI,
                  "Transit to The Labyrinth": Rule(TRANSIT, "", "Behind a locked door in the west wing.", ("Knossos LLC facility key",)),
                  "Transit to Terminal": Rule(TRANSIT, "21:00 to 6:00", "Only between 21:00 and 6:00, and with a pass for the port.")},
    "Reserve": {"Cliff Descent": ROPE,
                "Sewer Manhole": Rule(BRING, "no backpack", leave="backpack"),
                "D-2": Rule(DO, "power", "Turn on the power with the lever in the bunker, then press the button beside the door."),
                "Bunker Hermetic Door": Rule(DO, "lever", "Pull the lever in the shack west of the white pawn barracks. It stays open for 4 minutes."),
                "Armored Train": Rule(LUCK, "", "The train comes when 16 to 12 minutes are left and stays for 7 minutes.")},
    "Interchange": {"Saferoom Exfil": Rule(BRING, "keycard", "Turn on the power station, flush the urinal in Burger Spot, use the keycard, and lock "
                                           "the door from inside.", ("Object #11SR keycard",)),
                    "Roadside Pipeline": NO_WIKI},
    "Streets of Tarkov": {"Courtyard": SMOKE, "Scav Checkpoint": NO_WIKI},
    "Ground Zero": {"Meat Truck Hatch": NO_WIKI, "Pinewood Basement (Co-Op)": NO_WIKI},
    "The Lab": {"Ventilation Shaft": Rule(BRING, "no backpack", leave="backpack"),
                "Sewage Conduit": Rule(DO, "drain", "Drain the water with the switch on the left in room B1. That takes 80 seconds."),
                "Cargo Elevator": power("room G1"), "Main Elevator": power("opposite room R4"), "Medical Block Elevator": power("room G6"),
                "Hangar Gate": Rule(DO, "switch", "Open the gate in cabin B24, on the second floor of the hangar."),
                "Parking Gate": Rule(DO, "switch", "Open the gate in room Y21 on the second floor, next to R22.")},
    "The Labyrinth": {"The Way Up": Rule(DO, "after 15 min", "Opens 15 minutes after the raid began.")},
    "Icebreaker": {"Helicopter": FLARE},
    "End of the Line": {"Flooded Basement": Rule(BRING, "no backpack", "Drain the water in the control room of the train station first.", leave="backpack")},
}


def rule(place, name):
    """What an exit of this map asks"""
    known = RULES.get(place, {}).get(name)
    if known:
        return known
    low = name.lower()
    return Rule(TRANSIT) if name.startswith("Transit to ") else FLARE if "(flare)" in low else CO_OP if "co-op" in low else \
        CAR if "v-ex" in low else Rule(LUCK) if "train" in low else Rule()
