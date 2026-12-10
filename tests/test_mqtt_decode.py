from hortis.core.mqtt import decode_payload


def test_json_with_nan():
    assert decode_payload(b'{"a": NaN, "b": nan, "c": 1.5, "name": "nanny"}') == {"a": None, "b": None, "c": 1.5, "name": "nanny"}


def test_text_and_bytes():
    assert decode_payload(b"PH calibration saved") == "PH calibration saved"
    assert decode_payload(b"\xff\xfe") == b"\xff\xfe"
    assert decode_payload(b"{broken") == "{broken"
