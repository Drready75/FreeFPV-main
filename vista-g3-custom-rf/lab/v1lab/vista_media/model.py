"""Host-only model of the statically verified Vista media-submit contract.

This module models object shape and lifecycle only. It does not serialize native
objects, interpret addresses, call a router, or provide a device/network/TX
backend. Exact installed-RTOS evidence establishes that node cleanup frees the
fragment headers but not their source buffers; the source owner must keep those
buffers valid through asynchronous task consumption.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from types import MappingProxyType

VISIBLE_MESSAGE_TYPE = 0x2004
MAC_TASK_ID = 0x50
STOCK_ROUTER_DESTINATION = 0x93
MEDIA_HEADER_LENGTH = 8
MAX_TOTAL_LENGTH = 0x000F_FFE0

STREAM_CLASS_MAP = MappingProxyType({1: 0, 2: 1, 6: 2, 7: 3, 8: 4})


class MediaModelError(ValueError):
    """Base class for rejected host-model inputs or transitions."""


class HeaderContractUnavailable(MediaModelError):
    """Raised when no exact eight-byte media-header validator was supplied."""


class HeaderValidationError(MediaModelError):
    """Raised when an exact media-header validator rejects an input."""


class OwnershipError(MediaModelError):
    """Raised for an invalid request-ownership transition."""


@dataclass(frozen=True, init=False)
class ValidatedMediaHeader:
    """Opaque eight-byte header accepted by a caller-supplied exact validator.

    Construction is intentionally routed through :func:`validate_media_header`.
    The model knows only the required length; it does not guess field meanings.
    """

    raw: bytes
    validator_name: str

    @classmethod
    def _from_validation(cls, raw: bytes, validator_name: str) -> "ValidatedMediaHeader":
        instance = object.__new__(cls)
        object.__setattr__(instance, "raw", raw)
        object.__setattr__(instance, "validator_name", validator_name)
        return instance


def validate_media_header(
    raw: bytes,
    *,
    validator: Callable[[bytes], bool] | None,
    validator_name: str,
) -> ValidatedMediaHeader:
    """Validate an opaque header, failing closed when its exact format is absent."""
    if validator is None:
        raise HeaderContractUnavailable(
            "the exact eight-byte media-header format is unavailable; "
            "a validator is required"
        )
    if not isinstance(raw, bytes) or len(raw) != MEDIA_HEADER_LENGTH:
        raise HeaderValidationError(
            f"media header must be exactly {MEDIA_HEADER_LENGTH} bytes"
        )
    if not isinstance(validator_name, str) or not validator_name.strip():
        raise HeaderValidationError("validator_name must identify the supplied format")
    try:
        accepted = validator(raw)
    except Exception as exc:
        raise HeaderValidationError("media-header validator failed") from exc
    if accepted is not True:
        raise HeaderValidationError("media-header validator rejected the input")
    return ValidatedMediaHeader._from_validation(raw, validator_name.strip())


def _require_uint(name: str, value: int, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise MediaModelError(f"{name} must be an integer from 0 through {maximum}")


@dataclass(frozen=True)
class FragmentSource:
    """Symbolic host-side source description; never a native address.

    ``identifier`` is diagnostic metadata only. The model never resolves or
    dereferences it.
    """

    identifier: str
    byte_length: int

    def __post_init__(self) -> None:
        if not isinstance(self.identifier, str) or not self.identifier.strip():
            raise MediaModelError("fragment source identifier must be nonempty text")
        _require_uint("fragment byte_length", self.byte_length, MAX_TOTAL_LENGTH)


@dataclass(frozen=True)
class MediaFragment:
    """One symbolic fragment in the verified +0x28 linked-chain order."""

    source: FragmentSource
    next_fragment: "MediaFragment | None" = None

    def __post_init__(self) -> None:
        if not isinstance(self.source, FragmentSource):
            raise MediaModelError("fragment source must be a FragmentSource")
        if self.next_fragment is not None and not isinstance(
            self.next_fragment, MediaFragment
        ):
            raise MediaModelError("next_fragment must be a MediaFragment or None")

    @property
    def byte_length(self) -> int:
        return self.source.byte_length


@dataclass(frozen=True)
class MediaNode:
    """Verified media-node fields represented without native layout or pointers."""

    first_fragment: MediaFragment
    sequence: int
    total_length: int
    stream_class: int
    mapped_stream_class: int
    media_header: ValidatedMediaHeader

    def __post_init__(self) -> None:
        if not isinstance(self.first_fragment, MediaFragment):
            raise MediaModelError("first_fragment must be a MediaFragment")
        _require_uint("sequence", self.sequence, 0xFFFF)
        _require_uint("total_length", self.total_length, MAX_TOTAL_LENGTH)
        if self.total_length < MEDIA_HEADER_LENGTH:
            raise MediaModelError("total_length must include the eight-byte media header")
        if (
            isinstance(self.stream_class, bool)
            or not isinstance(self.stream_class, int)
            or self.stream_class not in STREAM_CLASS_MAP
        ):
            raise MediaModelError(
                f"stream_class must be one of {tuple(STREAM_CLASS_MAP)}"
            )
        if self.mapped_stream_class != STREAM_CLASS_MAP[self.stream_class]:
            raise MediaModelError("mapped_stream_class does not match stream_class")
        if not isinstance(self.media_header, ValidatedMediaHeader):
            raise HeaderContractUnavailable("media node requires a validated media header")

        chain_length = 0
        seen: set[int] = set()
        fragment: MediaFragment | None = self.first_fragment
        while fragment is not None:
            identity = id(fragment)
            if identity in seen:
                raise MediaModelError("fragment chain must be acyclic")
            seen.add(identity)
            if fragment.byte_length > MAX_TOTAL_LENGTH - chain_length:
                raise MediaModelError("fragment chain exceeds the media length bound")
            chain_length += fragment.byte_length
            fragment = fragment.next_fragment
        if self.first_fragment.byte_length != MEDIA_HEADER_LENGTH:
            raise MediaModelError("first fragment must represent the eight-byte media header")
        if chain_length != self.total_length:
            raise MediaModelError("fragment-chain length does not match total_length")

    @property
    def submitted_payload_length(self) -> int:
        """Value passed to the verified ring submit: ``total_length - 8``."""
        return self.total_length - MEDIA_HEADER_LENGTH

    def fragments(self) -> Iterator[MediaFragment]:
        """Iterate the validated acyclic chain created by this module."""
        fragment: MediaFragment | None = self.first_fragment
        while fragment is not None:
            yield fragment
            fragment = fragment.next_fragment


@dataclass(frozen=True)
class VisibleMediaMessage:
    """Visible RTOS message model with the verified media type and node field."""

    media_node: MediaNode
    visible_type: int = VISIBLE_MESSAGE_TYPE

    def __post_init__(self) -> None:
        if not isinstance(self.media_node, MediaNode):
            raise MediaModelError("media_node must be a MediaNode")
        if self.visible_type != VISIBLE_MESSAGE_TYPE:
            raise MediaModelError(
                f"visible media message type must be {VISIBLE_MESSAGE_TYPE:#x}"
            )


class OwnershipState(Enum):
    """Known message/media-node ownership states in the host simulation."""

    CALLER_OWNED = auto()
    ROUTE_PENDING = auto()
    ROUTER_OWNED = auto()
    TASK_OWNED = auto()
    RELEASED = auto()


class FragmentOwnership(Enum):
    """Verified lifetime boundary for fragment source buffers."""

    CALLER_OWNED_MUST_OUTLIVE_TASK_CONSUMPTION = auto()


@dataclass(frozen=True)
class OwnershipSnapshot:
    message: OwnershipState
    media_node: OwnershipState
    fragment_sources: FragmentOwnership


class StockRouterRequest:
    """A non-executable request for the verified stock routing path.

    Lifecycle methods record outcomes supplied by a simulation. They perform no
    routing. The message, media node and fragment headers move together because
    exact static evidence establishes their final task cleanup. Fragment source
    buffers stay caller-owned and must remain valid until task consumption.
    """

    __slots__ = ("_message", "_state")

    def __init__(self, message: VisibleMediaMessage) -> None:
        self._message: VisibleMediaMessage | None = message
        self._state = OwnershipState.CALLER_OWNED

    @property
    def stock_router_destination(self) -> int:
        return STOCK_ROUTER_DESTINATION

    @property
    def mac_task_id(self) -> int:
        return MAC_TASK_ID

    @property
    def visible_message_type(self) -> int:
        return VISIBLE_MESSAGE_TYPE

    @property
    def uses_stock_router(self) -> bool:
        return True

    @property
    def ownership(self) -> OwnershipSnapshot:
        return OwnershipSnapshot(
            message=self._state,
            media_node=self._state,
            fragment_sources=(
                FragmentOwnership.CALLER_OWNED_MUST_OUTLIVE_TASK_CONSUMPTION
            ),
        )

    @property
    def caller_message(self) -> VisibleMediaMessage | None:
        """Model the caller pointer, which is cleared after accepted handoff."""
        return self._message

    def begin_route(self) -> VisibleMediaMessage:
        """Begin one simulated call through the stock router."""
        if self._state is not OwnershipState.CALLER_OWNED or self._message is None:
            raise OwnershipError("only a caller-owned request can begin routing")
        self._state = OwnershipState.ROUTE_PENDING
        return self._message

    def route_accepted(self) -> None:
        """Record successful stock-router ownership transfer and clear caller view."""
        if self._state is not OwnershipState.ROUTE_PENDING:
            raise OwnershipError("route acceptance requires a pending route")
        self._state = OwnershipState.ROUTER_OWNED
        self._message = None

    def route_failed(self) -> None:
        """Release known caller allocations after a rejected/failed route."""
        if self._state is not OwnershipState.ROUTE_PENDING:
            raise OwnershipError("route failure requires a pending route")
        self._release_known_objects()

    def task_received(self) -> None:
        """Record delivery from the stock router to MAC_MEDIA_TX."""
        if self._state is not OwnershipState.ROUTER_OWNED:
            raise OwnershipError("task receipt requires router ownership")
        self._state = OwnershipState.TASK_OWNED

    def task_completed(self) -> None:
        """Record the verified task cleanup of the message and media node."""
        if self._state is not OwnershipState.TASK_OWNED:
            raise OwnershipError("task completion requires task ownership")
        self._release_known_objects()

    def cleanup_failure(self) -> None:
        """Idempotently clean caller/pending state, but never reclaim transferred state."""
        if self._state is OwnershipState.RELEASED:
            return
        if self._state not in (
            OwnershipState.CALLER_OWNED,
            OwnershipState.ROUTE_PENDING,
        ):
            raise OwnershipError("cannot reclaim objects after ownership transfer")
        self._release_known_objects()

    def _release_known_objects(self) -> None:
        self._message = None
        self._state = OwnershipState.RELEASED

    @contextmanager
    def routing_attempt(self) -> Iterator[VisibleMediaMessage]:
        """Fail closed and clean up unless the simulation records an outcome."""
        message = self.begin_route()
        try:
            yield message
        except BaseException:
            if self._state is OwnershipState.ROUTE_PENDING:
                self._release_known_objects()
            raise
        if self._state is OwnershipState.ROUTE_PENDING:
            self._release_known_objects()
            raise OwnershipError("route attempt ended without an explicit outcome")


def build_stock_router_request(
    *,
    media_header: ValidatedMediaHeader,
    payload_fragments: Sequence[FragmentSource],
    sequence: int,
    stream_class: int,
) -> StockRouterRequest:
    """Build a bounded, symbolic type-0x2004 stock-router request.

    All caller inputs are validated before model objects are linked, so a build
    failure leaves no partially built request requiring cleanup.
    """
    if not isinstance(media_header, ValidatedMediaHeader):
        raise HeaderContractUnavailable(
            "media_header must come from validate_media_header with an exact format"
        )
    _require_uint("sequence", sequence, 0xFFFF)
    if (
        isinstance(stream_class, bool)
        or not isinstance(stream_class, int)
        or stream_class not in STREAM_CLASS_MAP
    ):
        raise MediaModelError(
            f"stream_class must be one of {tuple(STREAM_CLASS_MAP)}"
        )
    if isinstance(payload_fragments, (str, bytes, bytearray)) or not isinstance(
        payload_fragments, Sequence
    ):
        raise MediaModelError("payload_fragments must be a sequence of FragmentSource")

    sources = tuple(payload_fragments)
    total_length = MEDIA_HEADER_LENGTH
    for source in sources:
        if not isinstance(source, FragmentSource):
            raise MediaModelError("every payload fragment must be a FragmentSource")
        if source.byte_length > MAX_TOTAL_LENGTH - total_length:
            raise MediaModelError(
                f"media total_length must not exceed {MAX_TOTAL_LENGTH:#x}"
            )
        total_length += source.byte_length

    # The required leading bytes are represented as their own symbolic source.
    # Their format remains opaque even after the supplied validator accepts them.
    all_sources = (
        FragmentSource("validated-media-header", MEDIA_HEADER_LENGTH),
        *sources,
    )
    next_fragment: MediaFragment | None = None
    for source in reversed(all_sources):
        next_fragment = MediaFragment(source=source, next_fragment=next_fragment)
    assert next_fragment is not None

    node = MediaNode(
        first_fragment=next_fragment,
        sequence=sequence,
        total_length=total_length,
        stream_class=stream_class,
        mapped_stream_class=STREAM_CLASS_MAP[stream_class],
        media_header=media_header,
    )
    return StockRouterRequest(VisibleMediaMessage(media_node=node))
