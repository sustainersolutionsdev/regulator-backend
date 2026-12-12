"""
v0.13.0 (task 1-2): Region, State and Country as lists (core/locations.py).
Pure: no server, Firestore or Gemini.
"""
import pytest

from core import locations as L


# --- The lists ------------------------------------------------------------------------

def test_regions_are_exactly_the_five_continents():
    assert L.CONTINENTS == ["North America", "South America", "Europe", "Asia", "Africa"]


def test_states_are_the_fifty_plus_dc():
    assert len(L.US_STATES) == 51 and "District of Columbia" in L.US_STATES
    assert len(L.STATE_CODES) == 51 and set(L.STATE_CODES.values()) == set(L.US_STATES)


def test_country_list_is_standard_and_usa_shows_as_usa():
    names = [n for _, n in L.COUNTRIES]
    assert len(names) == len(set(names)) == 251
    assert "USA" in names and "United States" not in names
    assert "European Union" in names and "Unknown Region" not in names and "Eurozone" not in names
    assert ("us", "USA") in L.COUNTRIES and ("eu", "European Union") in L.COUNTRIES


@pytest.mark.parametrize("typed,name", [
    ("United States", "USA"), ("U.S.", "USA"), ("us", "USA"), ("United States of America", "USA"),
    ("france", "France"), ("UK", "United Kingdom"), ("EU", "European Union"),
    ("European Union member states", "European Union"), ("Bosnia and Herzegovina", "Bosnia & Herzegovina"),
    ("Cote d'Ivoire", "Côte d’Ivoire"), ("Myanmar", "Myanmar"), ("DE", "Germany"), ("Atlantis", None), ("", None),
])
def test_country_name(typed, name):
    assert L.country_name(typed) == name


# --- Mapping values from before v0.13.0 (the brief's table) ----------------------------

@pytest.mark.parametrize("old,regions,states", [
    ("APJ", ["Asia"], []), ("Asia", ["Asia"], []),
    ("EU", ["Europe"], []), ("EMEA", ["Europe"], []), ("Europe", ["Europe"], []), ("UK", ["Europe"], []),
    ("North America", ["North America"], []),
    ("Latin America", ["South America"], []),
    ("Americas", ["North America", "South America"], []),
    ("California", ["North America"], ["California"]),
    ("CA", ["North America"], ["California"]),
    ("NM", ["North America"], ["New Mexico"]),
    ("California, New Mexico", ["North America"], ["California", "New Mexico"]),
    ("Federal", ["Federal"], []),
    ("Middle East and North Africa", ["Middle East and North Africa"], []),
    ("", [], []), (None, [], []),
])
def test_map_legacy_region(old, regions, states):
    assert L.map_legacy_region(old) == (regions, states)


@pytest.mark.parametrize("old,countries,unmatched", [
    ("USA", ["USA"], []), ("United States", ["USA"], []),
    ("USA, Canada", ["USA", "Canada"], []), ("France / Germany", ["France", "Germany"], []),
    ("Atlantis", ["Atlantis"], ["Atlantis"]), ("USA, Atlantis", ["USA", "Atlantis"], ["Atlantis"]),
    ("", [], []),
])
def test_map_legacy_country(old, countries, unmatched):
    assert L.map_legacy_country(old) == (countries, unmatched)


# (legacy_locations, the whole-record conversion, moved to the migration tool
#  in v0.14.0: tests/test_migrate_regions_v013.py.)


# --- Readers ---------------------------------------------------------------------------

def test_readers_read_the_lists_only_v014():
    """v0.14.0 (task 12): the old `region` / `country` texts are never read."""
    new = {"regions": ["Europe", "Europe"], "states": [], "countries": ["France"], "region": "CA", "country": "USA"}
    assert L.locations_of(new) == {"regions": ["Europe"], "states": [], "countries": ["France"]}
    old = {"region": "CA", "country": "USA"}
    assert L.locations_of(old) == {"regions": [], "states": [], "countries": []}
    assert L.regions_of(old) == [] and L.countries_of(old) == [] and L.states_of(old) == []
    assert L.locations_of({}) == {"regions": [], "states": [], "countries": []}
    assert L.regions_of({"regions": "Europe"}) == []  # not a list: nothing
    assert not hasattr(L, "legacy_locations") and not hasattr(L, "_has_lists")


# --- Lists from the API -----------------------------------------------------------------

def test_normalise_tidies_and_checks():
    got, errors = L.normalise(["europe", "Middle East", "Europe", " "], ["ca", "Nevada"], ["United States", "France"])
    assert got == {"regions": ["Europe", "Middle East"], "states": ["California", "Nevada"], "countries": ["USA", "France"]}
    assert errors == []


def test_states_need_the_usa_and_must_be_states():
    got, errors = L.normalise([], ["California"], ["France"])
    assert got["states"] == [] and errors == []
    _, errors = L.normalise([], ["Narnia"], ["USA"])
    assert errors == ["Unknown state: Narnia"]


def test_bare_other_and_bad_shapes_are_errors():
    _, errors = L.normalise(["Other"], [], [])
    assert errors == ["Enter a name for the Other region"]
    _, errors = L.normalise("Europe", [], [])
    assert errors == ["'regions' must be a list of names"]
    _, errors = L.normalise(["x" * 101], [], [])
    assert errors == ["'regions' is too long"]


def test_unknown_country_is_kept_as_typed():
    got, errors = L.normalise([], [], ["Atlantis"])
    assert got["countries"] == ["Atlantis"] and errors == []


def test_from_request_ignores_the_old_single_texts_v014():
    """v0.14.0 (task 12): `region` / `country` are no longer accepted."""
    data = {"region": "NM", "country": "Canada", "title": "x"}
    got, errors = L.from_request(data)
    assert got == {"regions": [], "states": [], "countries": []}
    assert errors == [] and "region" not in data and "country" not in data
    got, _ = L.from_request({"regions": ["Asia"], "region": "CA", "countries": None, "country": "Japan"})
    assert got == {"regions": ["Asia"], "states": [], "countries": []}


# --- PATCH /regulations/{id}: merging what was sent with the record ----------------------

def _patch(changes, current):
    from core.regulation_routes import _location_update
    errors = []
    out = _location_update(dict(changes), current, errors)
    return out, errors


def test_patch_without_location_fields_writes_none():
    assert _patch({"title": "x"}, {"regions": ["Europe"]}) == ({}, [])


def test_patch_keeps_unsent_lists_and_clears_states_without_the_usa():
    current = {"regions": ["North America"], "states": ["California"], "countries": ["USA"]}
    out, _ = _patch({"states": ["California", "Nevada"]}, current)
    assert out == {"regions": ["North America"], "states": ["California", "Nevada"], "countries": ["USA"]}
    out, _ = _patch({"countries": ["Canada"]}, current)
    assert out == {"regions": ["North America"], "states": [], "countries": ["Canada"]}
    out, _ = _patch({"regions": None}, current)
    assert out["regions"] == [] and out["states"] == ["California"]


def test_patch_ignores_the_old_texts_v014():
    """v0.14.0 (task 12): the old web app's `region` / `country` change nothing."""
    current = {"regions": ["Europe"], "states": [], "countries": ["France"], "region": "CA", "country": "USA"}
    assert _patch({"region": "NM", "country": "Canada"}, current) == ({}, [])
    out, _ = _patch({"regions": ["Asia"], "region": "NM"}, current)
    assert out == {"regions": ["Asia"], "states": [], "countries": ["France"]}


def test_api_responses_carry_lists_and_never_the_old_texts():
    from core.regulation_routes import with_document_flags
    out = with_document_flags({"id": "r1", "regions": ["Europe"], "states": [], "countries": ["France"],
                               "region": "CA", "country": "USA", "documents": []})
    assert (out["regions"], out["states"], out["countries"]) == (["Europe"], [], ["France"])
    assert "region" not in out and "country" not in out
    bare = with_document_flags({"id": "r2", "region": "CA", "country": "USA", "documents": []})
    assert (bare["regions"], bare["states"], bare["countries"]) == ([], [], [])  # v0.14.0: never converted
