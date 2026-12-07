"""Domain models and parsing of raw API payloads."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Sequence


def parse_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp as returned by iNaturalist."""
    if not value:
        return None

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_location(
    value: str | None,
) -> tuple[float | None, float | None]:
    """Parse an iNaturalist "latitude,longitude" location string."""
    if not value:
        return None, None

    try:
        latitude, longitude = value.split(",")
        return float(latitude), float(longitude)
    except (ValueError, AttributeError):
        return None, None


# Geoprivacies which hide the real coordinates of a record:
# "obscured" replaces them with randomised ones, "private" withholds
# them entirely. Any other value - in practice a missing one, which is
# the "open" default - leaves the location public.
HIDDEN_LOCATION_GEOPRIVACY = frozenset({"obscured", "private"})


def is_hidden_geoprivacy(geoprivacy: str | None) -> bool:
    """Whether a geoprivacy value hides the real coordinates.

    Records with a hidden location do have usable coordinates for
    project curators, just not in the field the public response is
    built from.
    """
    return (geoprivacy or "").lower() in HIDDEN_LOCATION_GEOPRIVACY


def hides_own_location(payload: Mapping[str, Any]) -> bool:
    """Whether the observer hid the location of their observation."""
    return is_hidden_geoprivacy(payload.get("geoprivacy"))


def hides_taxon_location(payload: Mapping[str, Any]) -> bool:
    """Whether the taxon hides the location of the observation.

    A threatened taxon is obscured by iNaturalist whatever the
    observer chose, so ``geoprivacy`` keeps reading "open" while
    ``location`` carries a randomised point (or none at all for a
    "private" taxon).
    """
    return is_hidden_geoprivacy(payload.get("taxon_geoprivacy"))


def hides_location(payload: Mapping[str, Any]) -> bool:
    """Whether the response publishes anything but real coordinates.

    Both geoprivacies hide them the same way: whichever of the two is
    imposed, ``location`` is a randomised point or missing.
    """
    return hides_own_location(payload) or hides_taxon_location(payload)


def is_location_public(payload: Mapping[str, Any]) -> bool:
    """Whether the location of an observation may be shown freely.

    The derived flag is stored as ``location_visibility``: the
    public interface renders coordinates of visible records only,
    the internal one renders all of them.

    A location is public only when neither geoprivacy hides it, so a
    visible row is one whose stored coordinates are those the
    observation publishes itself. Whichever of the two hides the
    point - the observer or the taxon - the real coordinates reach us
    in the curator-only ``private_location`` at most, which entrusts
    us with the record but does not release the point, so the row
    stays hidden.
    """
    return not hides_location(payload)


def effective_location(
    payload: Mapping[str, Any],
) -> tuple[float | None, float | None]:
    """The coordinates to store for a raw observation payload.

    Observations which hide nothing publish their coordinates in
    ``location``. Hidden ones do not, whichever geoprivacy hides
    them: the field carries a randomised point for an obscured
    observation and nothing for a private one, so the real
    coordinates are read from ``private_location``, the field the API
    gives to project curators instead. The API leaves that one out
    when the observer did not grant the curator coordinate access,
    and the observation is then stored without a location.
    """
    if hides_location(payload):
        return parse_location(payload.get("private_location"))

    return parse_location(payload.get("location"))


@dataclass(frozen=True)
class Taxon:
    """An iNaturalist taxon as referenced by an observation."""

    id: int
    name: str | None
    rank: str | None
    data: Mapping[str, Any]

    @classmethod
    def from_api(cls, payload: Mapping[str, Any]) -> "Taxon":
        return cls(
            id=payload["id"],
            name=payload.get("name"),
            rank=payload.get("rank"),
            data=payload,
        )


@dataclass(frozen=True)
class User:
    """The iNaturalist user who created an observation."""

    id: int | None
    login: str | None


@dataclass(frozen=True)
class Observation:
    """An iNaturalist observation."""

    id: int
    created_at: datetime | None
    updated_at: datetime | None
    observed_on: str | None
    taxon: Taxon | None
    user: User
    latitude: float | None
    longitude: float | None
    positional_accuracy: float | None
    quality_grade: str | None
    species_guess: str | None
    location_visibility: bool
    data: Mapping[str, Any]

    @property
    def is_located(self) -> bool:
        """Whether the API let us store usable coordinates for it."""
        return self.latitude is not None and self.longitude is not None

    @classmethod
    def from_api(cls, payload: Mapping[str, Any]) -> "Observation":
        taxon_payload = payload.get("taxon") or None
        user_payload = payload.get("user") or {}
        latitude, longitude = effective_location(payload)

        return cls(
            id=payload["id"],
            created_at=parse_datetime(payload.get("created_at")),
            updated_at=parse_datetime(payload.get("updated_at")),
            observed_on=payload.get("observed_on"),
            taxon=(
                Taxon.from_api(taxon_payload)
                if taxon_payload else None
            ),
            user=User(
                id=user_payload.get("id"),
                login=user_payload.get("login"),
            ),
            latitude=latitude,
            longitude=longitude,
            positional_accuracy=payload.get("positional_accuracy"),
            quality_grade=payload.get("quality_grade"),
            species_guess=payload.get("species_guess"),
            location_visibility=is_location_public(payload),
            data=payload,
        )


@dataclass(frozen=True)
class ColUsage:
    """A ChecklistBank name usage related to an iNaturalist taxon."""

    id: str
    name: str | None
    authorship: str | None
    rank: str | None
    status: str | None
    label: str | None
    data: Mapping[str, Any]

    @classmethod
    def from_api(cls, payload: Mapping[str, Any]) -> "ColUsage":
        return cls(
            id=payload["id"],
            name=payload.get("name"),
            authorship=payload.get("authorship"),
            rank=payload.get("rank"),
            status=payload.get("status"),
            label=payload.get("label"),
            data=payload,
        )


@dataclass(frozen=True)
class ColResolution:
    """Result of resolving an iNaturalist taxon via ChecklistBank.

    Wraps the ``/related`` response of the iNaturalist dataset on
    ChecklistBank and selects the accepted usage, whose id maps to
    the Catalogue of Life (CoL) identifier of the taxon.
    """

    usage: ColUsage | None
    data: tuple[Mapping[str, Any], ...]

    @classmethod
    def from_related_response(
        cls, payload: Sequence[Mapping[str, Any]]
    ) -> "ColResolution":
        """Pick the first accepted usage from the related usages."""

        accepted = next(
            (
                usage
                for usage in payload
                if usage.get("status") == "accepted"
            ),
            None,
        )

        return cls(
            usage=ColUsage.from_api(accepted) if accepted else None,
            data=tuple(payload),
        )

    @property
    def col_id(self) -> str | None:
        """CoL identifier of the resolved usage (e.g. ``L3KM``)."""
        if self.usage is not None:
            return self.usage.id
        return None

    @property
    def col_name(self) -> str | None:
        if self.usage is not None:
            return self.usage.name
        return None

    @property
    def col_rank(self) -> str | None:
        if self.usage is not None:
            return self.usage.rank
        return None

    @property
    def status(self) -> str:
        """Resolution status derived from the related usages.

        An accepted usage means "matched"; anything else (empty
        response, synonyms only, ...) stays explicitly "unmatched".
        """
        if self.usage is not None:
            return "matched"
        return "unmatched"
