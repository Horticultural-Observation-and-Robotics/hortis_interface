import pytest

from hortis.core import settings as st

SPEC = {
    "n": {"type": "int", "default": 5, "min": 1, "max": 10},
    "f": {"type": "float", "default": 0.5},
    "b": {"type": "bool", "default": False},
    "c": {"type": "choice", "choices": ["a", "b"], "default": "a"},
    "s": {"type": "string", "default": "", "pattern": r"[a-z]+", "pattern_hint": "lowercase only"},
    "times": {"type": "list", "item": {"type": "string", "allow_empty": False}, "default": []},
    "rows": {"type": "list", "key": "key", "default": [], "fields": {
        "key": {"type": "string", "allow_empty": False}, "v": {"type": "float", "default": 1.0}}},
}


def test_spec_check():
    st.check_spec(SPEC)
    with pytest.raises(ValueError):
        st.check_spec({"x": {"type": "nope"}})
    with pytest.raises(ValueError):
        st.check_spec({"x": {"type": "int", "default": "abc"}})


def test_coercion_from_form_strings():
    vals, errs = st.validate(SPEC, {"n": "7", "f": "1.5", "b": "on", "c": "b"})
    assert errs == {} and vals["n"] == 7 and vals["f"] == 1.5 and vals["b"] is True and vals["c"] == "b"


def test_errors_are_per_field():
    _, errs = st.validate(SPEC, {"n": 11, "s": "ABC", "zzz": 1, "c": "q", "f": "x"})
    assert set(errs) == {"n", "s", "zzz", "c", "f"}
    assert errs["s"] == "lowercase only"


def test_lists():
    vals, errs = st.validate(SPEC, {"rows": [{"key": "a"}, {"key": "b", "v": "2"}], "times": ["06:00"]})
    assert errs == {} and vals["rows"] == [{"key": "a", "v": 1.0}, {"key": "b", "v": 2.0}]
    _, errs = st.validate(SPEC, {"rows": [{"key": "a"}, {"key": "a"}]})
    assert "used twice" in errs["rows"]
    _, errs = st.validate(SPEC, {"times": [""]})
    assert "item 1" in errs["times"]


def test_stored_values_fall_back_to_defaults():
    vals, warnings = st.load_stored(SPEC, {"n": 99, "c": "b", "gone": 1})
    assert vals["n"] == 5 and vals["c"] == "b" and len(warnings) == 1
