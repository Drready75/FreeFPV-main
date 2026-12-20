import pytest

from v1lab.vista_media import (
    FragmentOwnership,
    FragmentSource,
    OwnershipError,
    OwnershipState,
    build_stock_router_request,
    validate_media_header,
)


HEADER = b"OWNRTEST"


def _request():
    header = validate_media_header(
        HEADER,
        validator=lambda raw: raw == HEADER,
        validator_name="deterministic-ownership-test-v1",
    )
    return build_stock_router_request(
        media_header=header,
        payload_fragments=(FragmentSource("payload", 32),),
        sequence=9,
        stream_class=2,
    )


def test_successful_stock_router_and_task_ownership_transitions():
    request = _request()
    message = request.begin_route()
    assert message.visible_type == 0x2004
    assert request.ownership.message is OwnershipState.ROUTE_PENDING
    assert request.caller_message is message

    request.route_accepted()
    assert request.ownership.message is OwnershipState.ROUTER_OWNED
    assert request.ownership.media_node is OwnershipState.ROUTER_OWNED
    assert request.caller_message is None

    request.task_received()
    assert request.ownership.message is OwnershipState.TASK_OWNED
    request.task_completed()
    assert request.ownership.message is OwnershipState.RELEASED
    assert request.ownership.media_node is OwnershipState.RELEASED
    assert request.caller_message is None
    assert (
        request.ownership.fragment_sources
        is FragmentOwnership.CALLER_OWNED_MUST_OUTLIVE_TASK_CONSUMPTION
    )


def test_route_rejection_releases_known_objects_and_cleanup_is_idempotent():
    request = _request()
    request.begin_route()
    request.route_failed()

    assert request.ownership.message is OwnershipState.RELEASED
    assert request.ownership.media_node is OwnershipState.RELEASED
    assert request.caller_message is None
    request.cleanup_failure()

    with pytest.raises(OwnershipError, match="caller-owned"):
        request.begin_route()


def test_routing_context_cleans_up_when_simulated_router_raises():
    request = _request()

    with pytest.raises(RuntimeError, match="simulated failure"):
        with request.routing_attempt() as message:
            assert message.media_node.total_length == 40
            raise RuntimeError("simulated failure")

    assert request.ownership.message is OwnershipState.RELEASED
    assert request.caller_message is None


def test_routing_context_fails_closed_without_explicit_outcome():
    request = _request()

    with pytest.raises(OwnershipError, match="explicit outcome"):
        with request.routing_attempt() as message:
            assert message.visible_type == 0x2004

    assert request.ownership.message is OwnershipState.RELEASED
    assert request.caller_message is None


def test_routing_context_preserves_accepted_transfer():
    request = _request()

    with request.routing_attempt():
        request.route_accepted()

    assert request.ownership.message is OwnershipState.ROUTER_OWNED
    assert request.caller_message is None


def test_failure_cleanup_never_reclaims_transferred_objects():
    request = _request()
    request.begin_route()
    request.route_accepted()

    with pytest.raises(OwnershipError, match="after ownership transfer"):
        request.cleanup_failure()
    assert request.ownership.message is OwnershipState.ROUTER_OWNED


def test_invalid_transition_order_is_rejected_deterministically():
    request = _request()
    with pytest.raises(OwnershipError, match="pending route"):
        request.route_accepted()
    with pytest.raises(OwnershipError, match="router ownership"):
        request.task_received()
    with pytest.raises(OwnershipError, match="task ownership"):
        request.task_completed()

    request.cleanup_failure()
    assert request.ownership.message is OwnershipState.RELEASED
