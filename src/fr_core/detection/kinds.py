"""The things the detector can report, their categories, and how to name them in a sentence.

All 80 kinds of the COCO data set, which the model knows. Which of them matter differs from door to door
(a chair on a porch is furniture, at a gate it is odd), so all are kept and named.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Category keys, in the order a visit names them.
ANIMAL = "animal"
PERSON = "person"
VEHICLE = "vehicle"
CARRIED = "carried"
OUTDOOR = "outdoor"
SPORTS = "sports"
KITCHEN = "kitchen"
FOOD = "food"
FURNITURE = "furniture"
ELECTRONICS = "electronics"
APPLIANCE = "appliance"
INDOOR = "indoor"
CATEGORIES = (ANIMAL, PERSON, VEHICLE, CARRIED, OUTDOOR, SPORTS, KITCHEN, FOOD, FURNITURE, ELECTRONICS,
              APPLIANCE, INDOOR)
# How each is called on the dashboard.
CATEGORY_NAMES = {
    ANIMAL: "Animals", PERSON: "People, face not seen", VEHICLE: "Vehicles", CARRIED: "Things people carry",
    OUTDOOR: "Street things", SPORTS: "Sports things", KITCHEN: "Kitchen things", FOOD: "Food",
    FURNITURE: "Furniture", ELECTRONICS: "Electronics", APPLIANCE: "Appliances", INDOOR: "Other things",
}


@dataclass(frozen=True)
class Kind:
    key: str
    category: str
    one: str  # "a dog", in a sentence
    many: str  # "dogs", after a number
    label: str = ""  # on a tag, when not the key

    @property
    def name(self) -> str:
        return self.label or self.key


# Index in the model's output: the COCO class number. Keys are what is saved, so they do not change.
KINDS: dict[int, Kind] = {
    0: Kind("person", PERSON, "somebody whose face was not seen", "people whose faces were not seen",
            "person, face not seen"),
    1: Kind("bicycle", VEHICLE, "a bicycle", "bicycles"),
    2: Kind("car", VEHICLE, "a car", "cars"),
    3: Kind("motorbike", VEHICLE, "a motorbike", "motorbikes"),
    4: Kind("aeroplane", VEHICLE, "an aeroplane", "aeroplanes"),
    5: Kind("bus", VEHICLE, "a bus", "buses"),
    6: Kind("train", VEHICLE, "a train", "trains"),
    7: Kind("truck", VEHICLE, "a truck", "trucks"),
    8: Kind("boat", VEHICLE, "a boat", "boats"),
    9: Kind("traffic_light", OUTDOOR, "a traffic light", "traffic lights", "traffic light"),
    10: Kind("fire_hydrant", OUTDOOR, "a fire hydrant", "fire hydrants", "fire hydrant"),
    11: Kind("stop_sign", OUTDOOR, "a stop sign", "stop signs", "stop sign"),
    12: Kind("parking_meter", OUTDOOR, "a parking meter", "parking meters", "parking meter"),
    13: Kind("bench", OUTDOOR, "a bench", "benches"),
    14: Kind("bird", ANIMAL, "a bird", "birds"),
    15: Kind("cat", ANIMAL, "a cat", "cats"),
    16: Kind("dog", ANIMAL, "a dog", "dogs"),
    17: Kind("horse", ANIMAL, "a horse", "horses"),
    18: Kind("sheep", ANIMAL, "a sheep", "sheep"),
    19: Kind("cow", ANIMAL, "a cow", "cows"),
    20: Kind("elephant", ANIMAL, "an elephant", "elephants"),
    21: Kind("bear", ANIMAL, "a bear", "bears"),
    22: Kind("zebra", ANIMAL, "a zebra", "zebras"),
    23: Kind("giraffe", ANIMAL, "a giraffe", "giraffes"),
    24: Kind("backpack", CARRIED, "a backpack", "backpacks"),
    25: Kind("umbrella", CARRIED, "an umbrella", "umbrellas"),
    26: Kind("handbag", CARRIED, "a handbag", "handbags"),
    27: Kind("tie", CARRIED, "a tie", "ties"),
    28: Kind("suitcase", CARRIED, "a suitcase", "suitcases"),
    29: Kind("frisbee", SPORTS, "a frisbee", "frisbees"),
    30: Kind("skis", SPORTS, "a pair of skis", "pairs of skis"),
    31: Kind("snowboard", SPORTS, "a snowboard", "snowboards"),
    32: Kind("sports_ball", SPORTS, "a sports ball", "sports balls", "sports ball"),
    33: Kind("kite", SPORTS, "a kite", "kites"),
    34: Kind("baseball_bat", SPORTS, "a baseball bat", "baseball bats", "baseball bat"),
    35: Kind("baseball_glove", SPORTS, "a baseball glove", "baseball gloves", "baseball glove"),
    36: Kind("skateboard", SPORTS, "a skateboard", "skateboards"),
    37: Kind("surfboard", SPORTS, "a surfboard", "surfboards"),
    38: Kind("tennis_racket", SPORTS, "a tennis racket", "tennis rackets", "tennis racket"),
    39: Kind("bottle", KITCHEN, "a bottle", "bottles"),
    40: Kind("wine_glass", KITCHEN, "a wine glass", "wine glasses", "wine glass"),
    41: Kind("cup", KITCHEN, "a cup", "cups"),
    42: Kind("fork", KITCHEN, "a fork", "forks"),
    43: Kind("knife", KITCHEN, "a knife", "knives"),
    44: Kind("spoon", KITCHEN, "a spoon", "spoons"),
    45: Kind("bowl", KITCHEN, "a bowl", "bowls"),
    46: Kind("banana", FOOD, "a banana", "bananas"),
    47: Kind("apple", FOOD, "an apple", "apples"),
    48: Kind("sandwich", FOOD, "a sandwich", "sandwiches"),
    49: Kind("orange", FOOD, "an orange", "oranges"),
    50: Kind("broccoli", FOOD, "some broccoli", "heads of broccoli"),
    51: Kind("carrot", FOOD, "a carrot", "carrots"),
    52: Kind("hot_dog", FOOD, "a hot dog", "hot dogs", "hot dog"),
    53: Kind("pizza", FOOD, "a pizza", "pizzas"),
    54: Kind("donut", FOOD, "a donut", "donuts"),
    55: Kind("cake", FOOD, "a cake", "cakes"),
    56: Kind("chair", FURNITURE, "a chair", "chairs"),
    57: Kind("sofa", FURNITURE, "a sofa", "sofas"),
    58: Kind("potted_plant", FURNITURE, "a potted plant", "potted plants", "potted plant"),
    59: Kind("bed", FURNITURE, "a bed", "beds"),
    60: Kind("dining_table", FURNITURE, "a dining table", "dining tables", "dining table"),
    61: Kind("toilet", FURNITURE, "a toilet", "toilets"),
    62: Kind("tv", ELECTRONICS, "a TV", "TVs", "TV"),
    63: Kind("laptop", ELECTRONICS, "a laptop", "laptops"),
    64: Kind("mouse", ELECTRONICS, "a computer mouse", "computer mice", "computer mouse"),
    65: Kind("remote", ELECTRONICS, "a remote", "remotes"),
    66: Kind("keyboard", ELECTRONICS, "a keyboard", "keyboards"),
    67: Kind("mobile_phone", ELECTRONICS, "a mobile phone", "mobile phones", "mobile phone"),
    68: Kind("microwave", APPLIANCE, "a microwave", "microwaves"),
    69: Kind("oven", APPLIANCE, "an oven", "ovens"),
    70: Kind("toaster", APPLIANCE, "a toaster", "toasters"),
    71: Kind("sink", APPLIANCE, "a sink", "sinks"),
    72: Kind("refrigerator", APPLIANCE, "a refrigerator", "refrigerators"),
    73: Kind("book", INDOOR, "a book", "books"),
    74: Kind("clock", INDOOR, "a clock", "clocks"),
    75: Kind("vase", INDOOR, "a vase", "vases"),
    76: Kind("scissors", INDOOR, "a pair of scissors", "pairs of scissors"),
    77: Kind("teddy_bear", INDOOR, "a teddy bear", "teddy bears", "teddy bear"),
    78: Kind("hair_drier", INDOOR, "a hair drier", "hair driers", "hair drier"),
    79: Kind("toothbrush", INDOOR, "a toothbrush", "toothbrushes"),
}

BY_KEY: dict[str, Kind] = {kind.key: kind for kind in KINDS.values()}


def phrase(key: str, count: int) -> str:
    """"a dog", "2 dogs"; a kind not known any more is still named."""
    kind = BY_KEY.get(key)
    if count <= 1:
        return kind.one if kind else key
    return f"{count} {kind.many if kind else key}"


def sort_key(key: str) -> tuple[int, str]:
    kind = BY_KEY.get(key)
    return (CATEGORIES.index(kind.category) if kind else len(CATEGORIES), key)


def name(key: str) -> str:
    """"dog", "traffic light": on a tag."""
    kind = BY_KEY.get(key)
    return kind.name if kind else key.replace("_", " ")


def shown(thing: dict[str, Any]) -> dict[str, Any]:
    """A thing as saved, with its name and its category's name, for a screen."""
    category = str(thing.get("category") or "")
    return {**thing, "name": name(str(thing.get("kind") or "")), "category_name": CATEGORY_NAMES.get(category, category)}
