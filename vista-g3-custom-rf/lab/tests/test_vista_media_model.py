import pytest

from v1lab.vista_media import (
    MAC_TASK_ID,
    MAX_TOTAL_LENGTH,
    MEDIA_HEADER_LENGTH,
    STOCK_ROUTER_DESTINATION,
    STREAM_CLASS_MAP,
    VISIBLE_MESSAGE_TYPE,
    FragmentOwnership,
    FragmentSource,
    HeaderContractUnavailable,
    HeaderValidationError,
    MediaModelError,
    OwnershipState,
    build_stock_router_request,
    validate_media_header,
)


KNOWN_TEST_HEADER = b"VSTATEST"


def _validated_header():
    return validate_media_header(
        KNOWN_TEST_HEADER,
        validator=lambda raw: raw == KNOWN_TEST_HEADER,
        validator_name="deterministic-test-format-v1",
    )


def test_unknown_media_header_contract_fails_closed():
    with pytest.raises(HeaderContractUnavailable, match="format is unavailable"):
        validate_media_header(
            KNOWN_TEST_HEADER,
            validator=None,
            validator_name="missing",
        )

    with pytest.raises(HeaderContractUnavailable, match="must come from"):
        build_stock_router_request(
            media_header=KNOWN_TEST_HEADER,
            payload_fragments=(),
            sequence=0,
            stream_class=1,
        )


@pytest.mark.parametrize("raw", [b"short", b"ninebytes!", bytearray(KNOWN_TEST_HEADER)])
def test_media_header_requires_exactly_eight_immutable_bytes(raw):
    with pytest.raises(HeaderValidationError, match="exactly 8 bytes"):
        validate_media_header(
            raw,
            validator=lambda _raw: True,
            validator_name="deterministic-test-format-v1",
        )


def test_media_header_validator_must_explicitly_accept_and_be_identified():
    with pytest.raises(HeaderValidationError, match="rejected"):
        validate_media_header(
            KNOWN_TEST_HEADER,
            validator=lambda _raw: False,
            validator_name="deterministic-test-format-v1",
        )
    with pytest.raises(HeaderValidationError, match="identify"):
        validate_media_header(
            KNOWN_TEST_HEADER,
            validator=lambda _raw: True,
            validator_name=" ",
        )

    def broken_validator(_raw):
        raise RuntimeError("format parser failed")

    with pytest.raises(HeaderValidationError, match="validator failed"):
        validate_media_header(
            KNOWN_TEST_HEADER,
            validator=broken_validator,
            validator_name="deterministic-test-format-v1",
        )


def test_builds_visible_2004_message_media_node_and_symbolic_fragment_chain():
    sources = (
        FragmentSource("annex-b-part-0", 11),
        FragmentSource("annex-b-part-1", 7),
    )
    request = build_stock_router_request(
        media_header=_validated_header(),
        payload_fragments=sources,
        sequence=0x1234,
        stream_class=7,
    )

    assert request.uses_stock_router is True
    assert request.stock_router_destination == STOCK_ROUTER_DESTINATION == 0x93
    assert request.mac_task_id == MAC_TASK_ID == 0x50
    assert request.visible_message_type == VISIBLE_MESSAGE_TYPE == 0x2004
    message = request.caller_message
    assert message is not None
    assert message.visible_type == VISIBLE_MESSAGE_TYPE

    node = message.media_node
    assert node.sequence == 0x1234
    assert node.stream_class == 7
    assert node.mapped_stream_class == 3
    assert node.total_length == MEDIA_HEADER_LENGTH + 11 + 7
    assert node.submitted_payload_length == 18
    assert node.media_header.raw == KNOWN_TEST_HEADER

    fragments = list(node.fragments())
    assert [fragment.source.identifier for fragment in fragments] == [
        "validated-media-header",
        "annex-b-part-0",
        "annex-b-part-1",
    ]
    assert [fragment.byte_length for fragment in fragments] == [8, 11, 7]
    assert fragments[0].next_fragment is fragments[1]
    assert fragments[1].next_fragment is fragments[2]
    assert fragments[2].next_fragment is None

    ownership = request.ownership
    assert ownership.message is OwnershipState.CALLER_OWNED
    assert ownership.media_node is OwnershipState.CALLER_OWNED
    assert (
        ownership.fragment_sources
        is FragmentOwnership.CALLER_OWNED_MUST_OUTLIVE_TASK_CONSUMPTION
    )


@pytest.mark.parametrize("stream_class,mapped", sorted(STREAM_CLASS_MAP.items()))
def test_verified_stream_class_mapping(stream_class, mapped):
    request = build_stock_router_request(
        media_header=_validated_header(),
        payload_fragments=(),
        sequence=0,
        stream_class=stream_class,
    )
    message = request.caller_message
    assert message is not None
    assert message.media_node.mapped_stream_class == mapped


def test_total_length_accepts_exact_bound_and_rejects_one_byte_more():
    request = build_stock_router_request(
        media_header=_validated_header(),
        payload_fragments=(
            FragmentSource("bounded-payload", MAX_TOTAL_LENGTH - MEDIA_HEADER_LENGTH),
        ),
        sequence=0xFFFF,
        stream_class=8,
    )
    message = request.caller_message
    assert message is not None
    assert message.media_node.total_length == MAX_TOTAL_LENGTH
    assert message.media_node.submitted_payload_length == MAX_TOTAL_LENGTH - 8

    with pytest.raises(MediaModelError, match="must not exceed"):
        build_stock_router_request(
            media_header=_validated_header(),
            payload_fragments=(
                FragmentSource(
                    "oversized-payload",
                    MAX_TOTAL_LENGTH - MEDIA_HEADER_LENGTH + 1,
                ),
            ),
            sequence=0,
            stream_class=1,
        )


def test_rejects_invalid_node_and_fragment_fields_without_partial_request():
    header = _validated_header()
    with pytest.raises(MediaModelError, match="sequence"):
        build_stock_router_request(
            media_header=header,
            payload_fragments=(),
            sequence=0x1_0000,
            stream_class=1,
        )
    with pytest.raises(MediaModelError, match="stream_class"):
        build_stock_router_request(
            media_header=header,
            payload_fragments=(),
            sequence=0,
            stream_class=3,
        )
    with pytest.raises(MediaModelError, match="FragmentSource"):
        build_stock_router_request(
            media_header=header,
            payload_fragments=(123,),
            sequence=0,
            stream_class=1,
        )
    with pytest.raises(MediaModelError, match="identifier"):
        FragmentSource("", 1)
