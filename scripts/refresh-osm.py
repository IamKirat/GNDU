"""Regenerate GNDU's bundled map data from a campus-sized OpenStreetMap extract."""

import argparse
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from shapely import LineString, MultiLineString, MultiPolygon, Point, Polygon, make_valid, to_geojson
from shapely.geometry import shape
from shapely.ops import polygonize_full, unary_union


DATA = Path(__file__).resolve().parents[1] / "public" / "data"
# Matches the initial campus viewport in CampusMap.tsx.
BOUNDS = "31.628,74.808,31.648,74.832"
ENDPOINTS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://ovp.dresel.systems/api-as/interpreter",
)
COPYRIGHT = "The data included in this document is from www.openstreetmap.org. The data is made available under ODbL."
MAJOR_ROADS = {"trunk", "primary", "secondary", "trunk_link", "primary_link", "secondary_link"}
PARKING = {"parking", "bicycle_parking", "motorcycle_parking"}
FOOD = {"cafe", "restaurant", "fast_food"}
FEATURE_AMENITIES = PARKING | FOOD | {"fountain", "drinking_water", "bus_station"}
GATES = {"gate", "lift_gate", "swing_gate", "bollard"}
FARMLAND = {"farmland", "farmyard", "orchard", "allotments"}
SPORTS = {"pitch", "stadium", "sports_centre", "playground", "track", "recreation_ground"}
GREEN_LEISURE = {"park", "garden", "nature_reserve"}
GREEN_LAND = {"grass", "greenery", "village_green"}
FEATURE_LANDUSE = FARMLAND | GREEN_LAND | {"recreation_ground", "construction"}
PLACE_SELECTORS = f"""\
  nwr["amenity"]({BOUNDS});
  nwr["man_made"]({BOUNDS});
  nwr["shop"]({BOUNDS});
  nwr["historic"]({BOUNDS});
  nwr["tourism"]({BOUNDS});
  nwr["leisure"]({BOUNDS});
  nwr["landuse"]({BOUNDS});
  nwr["natural"]({BOUNDS});
  nwr["office"]({BOUNDS});
  nwr["craft"]({BOUNDS});
  nwr["emergency"]({BOUNDS});
  nwr["public_transport"]({BOUNDS});
  nwr["power"]({BOUNDS});
  node["barrier"~"^({'|'.join(sorted(GATES))})$"]({BOUNDS});
  nwr[historic=aircraft]({BOUNDS});
  nwr[man_made=aircraft]({BOUNDS});
  nwr["tourism"~"^(artwork|theme_park)$"]({BOUNDS});
  nwr["leisure"~"^({'|'.join(sorted(SPORTS | GREEN_LEISURE | {'swimming_pool'}))})$"]({BOUNDS});
  nwr["landuse"~"^({'|'.join(sorted(FEATURE_LANDUSE))})$"]({BOUNDS});
  wr[building]["building"!="no"]({BOUNDS});
"""


def overpass_query(selectors):
    return f"[out:json][timeout:45];\n(\n{selectors});\nout geom;"


QUERY = overpass_query(f"  way[highway]({BOUNDS});\n" + PLACE_SELECTORS)
PLACES_QUERY = overpass_query(PLACE_SELECTORS)


def validate_extract(data):
    if (
        not isinstance(data, dict)
        or data.get("remark")
        or not isinstance(data.get("elements"), list)
        or not data["elements"]
    ):
        raise ValueError("Overpass returned an empty or incomplete extract")
    return data


def fetch_extract(endpoint, last_update, query=QUERY, max_attempts=2):
    failures = []
    for url in (endpoint,) if endpoint else ENDPOINTS:
        request = Request(
            url,
            data=urlencode({"data": query}).encode("utf-8"),
            headers={"User-Agent": "GNDU campus map refresh (https://github.com/IamKirat/GNDU)"},
        )
        for attempt in range(max_attempts):
            try:
                with urlopen(request, timeout=60) as response:
                    data = validate_extract(json.load(response))
                timestamp = data.get("osm3s", {}).get("timestamp_osm_base")
                if not isinstance(timestamp, str):
                    raise ValueError("Overpass response has no snapshot timestamp")
                updated = datetime.fromisoformat(timestamp)
                if updated.tzinfo is None or (last_update and updated < last_update):
                    raise ValueError("Overpass response predates the last published snapshot")
                print(f"Using {url} (OpenStreetMap snapshot {timestamp})")
                return data
            except (URLError, TimeoutError, ValueError) as error:
                can_retry = isinstance(error, (URLError, TimeoutError))
                if isinstance(error, HTTPError):
                    can_retry = error.code in {502, 503, 504}
                if attempt + 1 < max_attempts and can_retry:
                    sleep(5)
                    continue
                failures.append(f"{url}: {error}")
                break
    raise RuntimeError("Could not fetch campus data: " + "; ".join(failures))


def way_coordinates(element):
    coordinates = element.get("geometry")
    if not coordinates or len(coordinates) < 2 or any(point is None for point in coordinates):
        raise ValueError(f"Missing coordinates for OSM way {element.get('id') or element.get('ref')}")
    return [(point["lon"], point["lat"]) for point in coordinates]


def relation_area(element):
    rings = {"outer": [], "inner": []}
    for member in element["members"]:
        if member["type"] == "way" and member["role"] in {"outer", "inner", ""}:
            rings[member["role"] or "outer"].append(LineString(way_coordinates(member)))
    areas = {}
    for role, lines in rings.items():
        polygons, cuts, dangles, invalid = polygonize_full(lines)
        if not all(leftover.is_empty for leftover in (cuts, dangles, invalid)):
            raise ValueError(f"Incomplete {role} rings for OSM relation {element['id']}")
        areas[role] = unary_union(list(polygons.geoms))
    if areas["outer"].is_empty:
        raise ValueError(f"No outer area for OSM relation {element['id']}")
    return areas["outer"].difference(areas["inner"])


def area_geometry(element):
    if element["type"] == "relation" and element["tags"].get("type") == "multipolygon":
        return relation_area(element)
    if element["type"] == "way":
        coordinates = way_coordinates(element)
        if len(coordinates) >= 4 and coordinates[0] == coordinates[-1]:
            return make_valid(Polygon(coordinates))
    return None


def parts(geometry, geometry_type):
    if geometry.is_empty:
        return []
    if isinstance(geometry, geometry_type):
        return [geometry]
    return [part for member in getattr(geometry, "geoms", ()) for part in parts(member, geometry_type)]


def clipped_geometry(geometry, campus, part_type, multi_type):
    clipped = geometry if campus.covers(geometry) else geometry.intersection(campus)
    visible = parts(clipped, part_type)
    if len(visible) == 1:
        return visible[0]
    if visible:
        return multi_type(visible)
    return None


def feature(element, geometry, **properties):
    osm_id = f"{element['type']}/{element['id']}"
    return {
        "type": "Feature",
        "properties": {"@id": osm_id, **dict(sorted(element["tags"].items())), **properties},
        "geometry": json.loads(to_geojson(geometry)),
        "id": osm_id,
    }


def land_kind(tags):
    if tags.get("man_made") in {"water_tower", "water_tank"} or (
        tags.get("man_made") == "storage_tank" and tags.get("content") in {"water", "drinking_water"}
    ):
        return "water_tank"
    if tags.get("amenity") in PARKING:
        return "parking"
    if tags.get("amenity") == "fountain":
        return "fountains"
    if tags.get("amenity") == "drinking_water":
        return "water"
    if tags.get("amenity") in FOOD:
        return "canteen"
    if tags.get("amenity") == "bus_station":
        return "transport"
    if tags.get("barrier") in GATES:
        return "gates"
    if tags.get("historic") == "aircraft" or tags.get("man_made") == "aircraft":
        return "historic"
    if tags.get("tourism") == "artwork":
        return "artwork"
    if tags.get("landuse") == "construction":
        return "construction"
    if tags.get("landuse") in FARMLAND:
        return "farms"
    if tags.get("leisure") in SPORTS or tags.get("landuse") == "recreation_ground":
        return "ground"
    if tags.get("leisure") == "swimming_pool":
        return "pool"
    if tags.get("leisure") in GREEN_LEISURE or tags.get("landuse") in GREEN_LAND or tags.get("tourism") == "theme_park":
        return "green"
    if any(tags.get(key) for key in ("amenity", "man_made", "shop", "historic", "tourism", "leisure", "landuse", "natural", "office", "craft", "emergency", "public_transport", "power")):
        return "other"
    return None


def map_datasets(elements, campus, include_roads=True):
    datasets = {"buildings": [], "land-use": []}
    if include_roads:
        datasets.update({"roads": [], "routing-roads": []})
    for element in sorted(elements, key=lambda item: (item["type"], item["id"])):
        tags = element.get("tags", {})
        element_type = element["type"]
        kind = land_kind(tags)
        highway = tags.get("highway")
        if element_type == "node" and kind:
            point = Point(element["lon"], element["lat"])
            if campus.covers(point):
                datasets["land-use"].append(feature(element, point, kind=kind))
        if include_roads and element_type == "way" and highway and tags.get("area") != "yes":
            line = LineString(way_coordinates(element))
            if any(campus.contains(Point(vertex)) for vertex in line.coords):
                datasets["routing-roads"].append(feature(element, line))
            visible = line if highway in MAJOR_ROADS else clipped_geometry(line, campus, LineString, MultiLineString)
            if visible is not None:
                datasets["roads"].append(feature(element, visible))

        building = tags.get("building") not in {None, "no"}
        if element_type == "node" or tags.get("area") == "no" or not (building or kind):
            continue
        area = area_geometry(element)
        if area is None:
            continue
        visible = clipped_geometry(area, campus, Polygon, MultiPolygon)
        if visible is not None and building:
            datasets["buildings"].append(feature(element, visible))
        if visible is not None and kind:
            datasets["land-use"].append(feature(element, visible, kind=kind))

    for name, features in datasets.items():
        if not features or len({item["id"] for item in features}) != len(features):
            raise ValueError(f"The extract produced empty or duplicate {name} data")
    return datasets


def read_snapshot(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def last_snapshot_timestamp(output, names):
    timestamps = [read_snapshot(output / f"{name}.geojson").get("timestamp") for name in names]
    return max((datetime.fromisoformat(value) for value in timestamps if value), default=None)


def write_datasets(datasets, output, timestamp):
    if all(read_snapshot(output / f"{name}.geojson").get("features") == items for name, items in datasets.items()):
        print("Campus map data is up to date")
        return
    envelope = {"type": "FeatureCollection", "generator": "OpenStreetMap API", "copyright": COPYRIGHT}
    if timestamp:
        envelope["timestamp"] = timestamp
    header = json.dumps(envelope, indent=2).removesuffix("\n}")
    # Stage every output before replacing any of the existing snapshots.
    with TemporaryDirectory(dir=output) as staging:
        for name, features in datasets.items():
            rows = ",\n".join("    " + json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in features)
            target = Path(staging) / f"{name}.geojson"
            target.write_text(header + ',\n  "features": [\n' + rows + "\n  ]\n}\n", encoding="utf-8", newline="\n")
            print(f"{name}: {len(features)} features")
        for file in Path(staging).iterdir():
            file.replace(output / file.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, help="Read a saved Overpass JSON response instead of fetching")
    source.add_argument("--endpoint", help="Use a specific Overpass interpreter")
    parser.add_argument("--output", type=Path, default=DATA, help="Directory for the generated GeoJSON files")
    args = parser.parse_args()

    campus_data = json.loads((DATA / "boundary.geojson").read_text(encoding="utf-8"))
    campus = unary_union([shape(item["geometry"]) for item in campus_data["features"]])
    if campus.is_empty or not campus.is_valid or campus.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Expected a valid GNDU boundary polygon")
    include_roads = True
    if args.input:
        extract = validate_extract(json.loads(args.input.read_text(encoding="utf-8-sig")))
    else:
        try:
            previous = last_snapshot_timestamp(args.output, ("buildings", "land-use", "roads", "routing-roads"))
            extract = fetch_extract(args.endpoint, previous)
        except RuntimeError as error:
            print(error, flush=True)
            print("Retrying with buildings and amenities so the existing road data stays available.", flush=True)
            include_roads = False
            previous = last_snapshot_timestamp(args.output, ("buildings", "land-use"))
            extract = fetch_extract(args.endpoint, previous, PLACES_QUERY, max_attempts=1)
    timestamp = extract.get("osm3s", {}).get("timestamp_osm_base")
    write_datasets(map_datasets(extract["elements"], campus, include_roads=include_roads), args.output, timestamp)


if __name__ == "__main__":
    main()
