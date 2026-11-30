"""Chaos: any answer of a local gateway.

iCom gateways answer with encrypted text: random, cut-off or damaged
ciphertexts, wrong padding, another key and texts that are no JSON object
end as one fixed iCom error, never as another exception and never with the
text of the answer. A K40 answer is a local observation or a local error.
Numbers beyond the float range and nesting beyond the parser's stack are an
unusable answer, never a crash further on.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math

import aiohttp
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.icom_client import (
    IcomError,
    IcomProblem,
    decode_answer,
)
from custom_components.bosch_buderus_heating.icom_crypto import derive_key, encrypt
from custom_components.bosch_buderus_heating.local_api.errors import (
    LocalResourceError,
    Problem,
)
from custom_components.bosch_buderus_heating.local_api.json import load_json
from custom_components.bosch_buderus_heating.local_transport import (
    LocalTransportError,
    read_response_body,
)
from custom_components.bosch_buderus_heating.pointt import InvalidPayload, PointTError
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.helpers.chaos_external import (
    SECRET,
    Answer,
    answer_server,
    bodies,
    json_text,
    mutated,
    nested,
)
from tests.helpers.icom_gateway import load_documents
from tests.test_local_api import EXAMPLES, read

pytestmark = pytest.mark.chaos

KEY = derive_key("abcd-efgh-ijkl-mnop", "private-secret")
OTHER_KEY = derive_key("abcd-efgh-ijkl-mnop", "another-secret")
DOCUMENTS = [document for _path, document in sorted(load_documents()[0].items())]
PATH = "/heatingCircuits/hc1/roomtemperature"


def _bounded(value: object, depth: int = 0) -> None:
    """Only finite numbers, infinite floats and integers inside the float range."""
    assert depth <= 64
    if isinstance(value, dict):
        for item in value.values():
            _bounded(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _bounded(item, depth + 1)
    elif isinstance(value, int) and not isinstance(value, bool):
        assert math.isfinite(float(value))


@st.composite
def ciphertexts(draw: st.DrawFn) -> bytes:
    """An answer as a gateway may send it, or damaged on its way."""
    plain = draw(st.sampled_from(DOCUMENTS).flatmap(mutated).map(json_text) | bodies())
    key = draw(st.sampled_from([KEY, KEY, OTHER_KEY]))
    text = encrypt(key, plain)
    damage = draw(
        st.sampled_from(["none", "cut", "flip", "padding", "spaces", "plain"])
    )
    if damage == "cut":
        text = text[: draw(st.integers(0, max(0, len(text) - 1)))]
    elif damage == "flip" and text:
        index = draw(st.integers(0, len(text) - 1))
        text = text[:index] + bytes([text[index] ^ 0x01]) + text[index + 1 :]
    elif damage == "padding":
        text = text.rstrip(b"=") + draw(st.sampled_from([b"", b"=", b"===", b"A"]))
    elif damage == "spaces":
        text = b"\r\n ".join(text[i : i + 7] for i in range(0, len(text), 7))
    elif damage == "plain":
        text = plain
    return text


@given(body=ciphertexts())
@example(body=encrypt(KEY, json_text({"id": PATH, "values": json.loads(nested(3000))})))
@example(
    body=encrypt(KEY, json_text({"id": PATH, "type": "floatValue", "value": 10**400}))
)
@example(body=encrypt(KEY, nested(100_000, closed=False)))
@example(body=base64.b64encode(b"\x00" * 15))
def test_any_icom_answer_is_a_document_or_an_icom_error(body: bytes) -> None:
    try:
        reply = decode_answer(KEY, body)
    except IcomError as err:
        assert isinstance(err.problem, IcomProblem)
        assert str(err) == err.problem.value
        assert (err.answer is not None) is (err.problem is IcomProblem.UNDECRYPTABLE)
        return
    assert isinstance(reply.document, dict)
    _bounded(reply.document)
    # The tree of an iCom system without a cloud reads it as a resource.
    with contextlib.suppress(PointTError):
        parse_resource(reply.document, path=PATH)


@pytest.mark.parametrize(
    "text", [b"null", b"false", b"42", b'"text"', b"[1, 2]", b"  -1.5e3  "]
)
def test_an_icom_json_text_that_is_no_object_is_an_unusable_answer(
    text: bytes,
) -> None:
    """Found by the chaos run: null, false or a number decrypted with the
    right passwords counted as noise of wrong passwords."""
    with pytest.raises(IcomError) as caught:
        decode_answer(KEY, encrypt(KEY, text))
    assert caught.value.problem is IcomProblem.UNUSABLE
    assert caught.value.answer is None


def test_icom_noise_is_still_an_undecryptable_answer() -> None:
    with pytest.raises(IcomError) as caught:
        decode_answer(KEY, encrypt(OTHER_KEY, json_text({"id": PATH, "value": 1})))
    assert caught.value.problem is IcomProblem.UNDECRYPTABLE
    assert caught.value.answer is not None


def test_a_deeply_nested_icom_text_is_an_unusable_answer() -> None:
    """The passwords fit; only this answer cannot be read any further."""
    document = {"id": PATH, "type": "floatValue", "values": json.loads(nested(3000))}
    with pytest.raises(IcomError) as caught:
        decode_answer(KEY, encrypt(KEY, json_text(document)))
    assert caught.value.problem is IcomProblem.UNUSABLE


def test_an_icom_number_beyond_the_float_range_is_no_reading() -> None:
    reply = decode_answer(
        KEY,
        encrypt(KEY, json_text({"id": PATH, "type": "floatValue", "value": 10**400})),
    )
    with pytest.raises(InvalidPayload):
        parse_resource(reply.document, path=PATH)


def test_an_icom_limit_beyond_the_float_range_leaves_the_reading() -> None:
    """Like a limit of the wrong type: not reported, the value stays."""
    document = {"id": PATH, "type": "floatValue", "value": 21.5, "minValue": 10**400}
    reply = decode_answer(KEY, encrypt(KEY, json_text(document)))
    resource = parse_resource(reply.document, path=PATH)
    assert resource.value == 21.5
    assert resource.metadata.minimum is None
    assert "minValue" in resource.metadata.metadata_issues


# --- K40 --------------------------------------------------------------------

RESPONSES = [row["response"] for row in EXAMPLES if isinstance(row["response"], dict)]


@st.composite
def k40_answers(draw: st.DrawFn) -> tuple[str, bytes]:
    base = draw(st.sampled_from(RESPONSES))
    body = draw(mutated(base).map(json_text) | bodies())
    return base["id"], body


@given(answer=k40_answers())
@example(
    answer=(PATH, b'{"id": "' + PATH.encode() + b'", "value": 1' + b"0" * 400 + b"}")
)
@example(answer=(PATH, nested(200_000, closed=False)))
@example(
    answer=(
        "/heatSources/hs1/refrigerant/compressorTemp",
        b'{"id": "/heatSources/hs1/refrigerant/compressorTemp", "type": ["floatValue"]'
        b', "writeable": 0, "value": 55, "unitOfMeasure": "C"}',
    )
)
def test_any_k40_answer_is_an_observation_or_a_local_error(
    answer: tuple[str, bytes],
) -> None:
    path, body = answer
    try:
        read(body, path=path)
    except LocalResourceError as err:
        assert isinstance(err.problem, Problem)
        assert SECRET not in f"{err} {err!r}"


@pytest.mark.parametrize("kind", [["floatValue"], {"floatValue": 1}, 1, None])
def test_a_k40_answer_with_a_type_that_is_no_text_is_invalid(kind: object) -> None:
    """Found by the chaos run: a list as the type stopped the reader with a
    TypeError instead of a local error."""
    path = "/heatSources/hs1/refrigerant/compressorTemp"
    document = {"id": path, "type": kind, "writeable": 0, "value": 55}
    with pytest.raises(LocalResourceError) as caught:
        read(json.dumps({**document, "unitOfMeasure": "C"}).encode(), path=path)
    assert caught.value.problem is Problem.INVALID_SCHEMA


@pytest.mark.parametrize("sign", [b"", b"-"])
def test_a_k40_integer_beyond_the_float_range_is_invalid_like_1e400(
    sign: bytes,
) -> None:
    with pytest.raises(LocalResourceError) as as_float:
        load_json(b'{"value": ' + sign + b"1e400}")
    with pytest.raises(LocalResourceError) as as_integer:
        load_json(b'{"value": ' + sign + b"1" + b"0" * 400 + b"}")
    assert as_integer.value.problem is as_float.value.problem is Problem.INVALID_JSON
    # The largest integer a float holds is still a number.
    assert load_json(b'{"value": ' + sign + b"1" + b"0" * 308 + b"}")["value"]


@pytest.mark.usefixtures("socket_enabled")
@given(
    answer=st.builds(
        Answer,
        st.just(200),
        st.fixed_dictionaries(
            {},
            optional={
                "Content-Type": st.sampled_from(
                    [
                        "application/json",
                        "application/json; charset=utf-8",
                        "application/json; charset=latin-1",
                        "text/html",
                    ]
                ),
                "Content-Encoding": st.sampled_from(["identity", "gzip", "br"]),
            },
        ),
        bodies(),
    ),
    limit=st.integers(1, 512),
)
async def test_a_k40_answer_body_is_read_only_within_its_limit(
    answer: Answer, limit: int
) -> None:
    async with (
        answer_server() as server,
        aiohttp.ClientSession(auto_decompress=False) as session,
    ):
        server.answer = answer
        async with session.get(server.url + "/resource") as response:
            try:
                body = await read_response_body(response, limit, lambda: True)
            except LocalTransportError:
                return
    assert len(body) <= limit
    assert body == answer.body
