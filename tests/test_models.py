"""Tests for domain model parsing."""

import unittest
from datetime import datetime, timezone

from inaturalist_harvestor.models import (
    ColResolution,
    effective_location,
    is_location_public,
    ColUsage,
    Observation,
    Taxon,
    parse_datetime,
    parse_location,
)


class ParseDatetimeTest(unittest.TestCase):

    def test_none(self):
        self.assertIsNone(parse_datetime(None))
        self.assertIsNone(parse_datetime(""))

    def test_z_suffix(self):
        parsed = parse_datetime("2024-05-01T12:30:00Z")
        self.assertIsNotNone(parsed.tzinfo)
        self.assertEqual(parsed.year, 2024)
        self.assertEqual(parsed.hour, 12)

    def test_offset(self):
        parsed = parse_datetime("2024-05-01T12:30:00+02:00")
        self.assertIsNotNone(parsed.tzinfo)


class ParseLocationTest(unittest.TestCase):

    def test_valid(self):
        self.assertEqual(
            parse_location("50.123,14.456"), (50.123, 14.456)
        )

    def test_missing(self):
        self.assertEqual(parse_location(None), (None, None))
        self.assertEqual(parse_location(""), (None, None))

    def test_invalid(self):
        self.assertEqual(parse_location("not,a,location"), (None, None))


class EffectiveLocationTest(unittest.TestCase):

    def test_open_observation_uses_the_public_location(self):
        for geoprivacy in (None, "", "open"):
            with self.subTest(geoprivacy=geoprivacy):
                self.assertEqual(
                    effective_location(
                        {
                            "geoprivacy": geoprivacy,
                            "location": "50.1,14.5",
                        }
                    ),
                    (50.1, 14.5),
                )

    def test_hidden_observation_uses_the_private_location(self):
        # The public location of an obscured observation is randomised
        # and the one of a private observation is missing, so the real
        # coordinates come from the curator-only field.
        for geoprivacy in ("obscured", "private", "Obscured"):
            with self.subTest(geoprivacy=geoprivacy):
                self.assertEqual(
                    effective_location(
                        {
                            "geoprivacy": geoprivacy,
                            "location": "50.0,14.0",
                            "private_location": "50.1,14.1",
                        }
                    ),
                    (50.1, 14.1),
                )

    def test_hidden_without_the_private_location_is_not_located(self):
        # The API omits private_location when the observer did not
        # grant the curator coordinate access: the randomised public
        # coordinates must never be mistaken for the real ones.
        for private_location in (None, ""):
            with self.subTest(private_location=private_location):
                self.assertEqual(
                    effective_location(
                        {
                            "geoprivacy": "obscured",
                            "location": "50.1,14.5",
                            "private_location": private_location,
                        }
                    ),
                    (None, None),
                )

    def test_missing_location(self):
        self.assertEqual(
            effective_location({"geoprivacy": None}), (None, None)
        )

        self.assertEqual(
            effective_location(
                {"geoprivacy": "private", "location": "50.1,14.5"}
            ),
            (None, None),
        )

    def test_hidden_taxon_uses_the_private_location(self):
        # A threatened taxon is obscured whatever the observer chose,
        # so the observation reads as open while its public point is
        # randomised (or, for a private taxon, missing): the real
        # coordinates come from the curator-only field either way.
        for taxon_geoprivacy in ("obscured", "private", "Obscured"):
            with self.subTest(taxon_geoprivacy=taxon_geoprivacy):
                self.assertEqual(
                    effective_location(
                        {
                            "geoprivacy": "open",
                            "taxon_geoprivacy": taxon_geoprivacy,
                            "location": "50.0,14.0",
                            "private_location": "50.1,14.1",
                        }
                    ),
                    (50.1, 14.1),
                )

    def test_hidden_taxon_without_the_private_location_is_unlocated(self):
        # Without the curator coordinate access the taxon-obscured
        # observation leaves us the randomised point alone, which is
        # no location to store.
        for taxon_geoprivacy in ("obscured", "private"):
            with self.subTest(taxon_geoprivacy=taxon_geoprivacy):
                self.assertEqual(
                    effective_location(
                        {
                            "geoprivacy": None,
                            "taxon_geoprivacy": taxon_geoprivacy,
                            "location": "50.1,14.5",
                        }
                    ),
                    (None, None),
                )

    def test_open_taxon_ignores_the_private_location(self):
        # The curator-only field is what we fall back to, never what we
        # prefer: an observation which hides nothing keeps publishing
        # its own coordinates.
        self.assertEqual(
            effective_location(
                {
                    "geoprivacy": "open",
                    "taxon_geoprivacy": "open",
                    "location": "50.1,14.5",
                    "private_location": "50.2,14.2",
                }
            ),
            (50.1, 14.5),
        )


class ObservationTest(unittest.TestCase):

    PAYLOAD = {
        "id": 123,
        "created_at": "2024-05-01T12:30:00Z",
        "updated_at": "2024-05-02T08:00:00Z",
        "observed_on": "2024-04-30",
        "species_guess": "Bee orchid",
        "taxon": {"id": 1, "name": "Ophrys apifera", "rank": "species"},
        "user": {"id": 42, "login": "naturalist"},
        "location": "50.1,14.5",
        "positional_accuracy": 20,
        "quality_grade": "research",
        "geoprivacy": None,
    }

    def test_from_api(self):
        observation = Observation.from_api(self.PAYLOAD)

        self.assertEqual(observation.id, 123)
        self.assertEqual(observation.observed_on, "2024-04-30")
        self.assertEqual(
            observation.updated_at,
            datetime(2024, 5, 2, 8, tzinfo=timezone.utc),
        )
        self.assertEqual(observation.latitude, 50.1)
        self.assertEqual(observation.longitude, 14.5)
        self.assertEqual(observation.quality_grade, "research")
        self.assertEqual(observation.species_guess, "Bee orchid")
        self.assertEqual(observation.user.login, "naturalist")
        self.assertTrue(observation.location_visibility)

        self.assertIsInstance(observation.taxon, Taxon)
        self.assertEqual(observation.taxon.id, 1)
        self.assertEqual(observation.taxon.name, "Ophrys apifera")

    def test_open_geoprivacy_is_public(self):
        # The API leaves geoprivacy out (null) for the default open
        # observations, both spellings are visible locations.
        for geoprivacy in (None, "", "open"):
            with self.subTest(geoprivacy=geoprivacy):
                observation = Observation.from_api(
                    {**self.PAYLOAD, "geoprivacy": geoprivacy}
                )

                self.assertTrue(observation.location_visibility)

    def test_hidden_geoprivacy_is_not_public(self):
        # Obscured observations carry randomised coordinates and
        # private ones none at all: neither may be shown publicly.
        for geoprivacy in ("obscured", "private"):
            with self.subTest(geoprivacy=geoprivacy):
                observation = Observation.from_api(
                    {**self.PAYLOAD, "geoprivacy": geoprivacy}
                )

                self.assertFalse(observation.location_visibility)

    def test_is_location_public_is_case_insensitive(self):
        self.assertFalse(
            is_location_public({"geoprivacy": "Obscured"})
        )
        self.assertTrue(is_location_public({"geoprivacy": "OPEN"}))
        self.assertFalse(
            is_location_public({"taxon_geoprivacy": "Obscured"})
        )
        self.assertTrue(
            is_location_public({"taxon_geoprivacy": "OPEN"})
        )

    def test_obscured_taxon_with_access_keeps_the_real_coordinates(self):
        # The observer published openly and only the threatened taxon
        # hides the point: the trust which hands its coordinates to
        # the project curators makes them storable, not publishable.
        for taxon_geoprivacy in ("obscured", "private"):
            with self.subTest(taxon_geoprivacy=taxon_geoprivacy):
                observation = Observation.from_api(
                    {
                        **self.PAYLOAD,
                        "taxon_geoprivacy": taxon_geoprivacy,
                        "location": "50.0,14.0",
                        "private_location": "50.1,14.1",
                    }
                )

                self.assertEqual(observation.latitude, 50.1)
                self.assertEqual(observation.longitude, 14.1)
                self.assertTrue(observation.is_located)
                self.assertFalse(observation.location_visibility)

    def test_obscured_taxon_without_access_is_not_public(self):
        # Without the curator coordinate access all we hold is the
        # randomised point, and even that would only misplace the
        # observation, not publish it.
        for taxon_geoprivacy in ("obscured", "private"):
            with self.subTest(taxon_geoprivacy=taxon_geoprivacy):
                observation = Observation.from_api(
                    {
                        **self.PAYLOAD,
                        "taxon_geoprivacy": taxon_geoprivacy,
                    }
                )

                self.assertIsNone(observation.latitude)
                self.assertIsNone(observation.longitude)
                self.assertFalse(observation.is_located)
                self.assertFalse(observation.location_visibility)

    def test_the_two_geoprivacies_hide_the_location_alike(self):
        # Whether the observer or the taxon hides the point makes no
        # difference: the curator coordinates are stored whenever we
        # are granted them, and nothing is published in either case.
        for geoprivacy, taxon_geoprivacy in (
            ("obscured", None),
            ("obscured", "obscured"),
            (None, "obscured"),
        ):
            with self.subTest(
                geoprivacy=geoprivacy,
                taxon_geoprivacy=taxon_geoprivacy,
            ):
                observation = Observation.from_api(
                    {
                        **self.PAYLOAD,
                        "geoprivacy": geoprivacy,
                        "taxon_geoprivacy": taxon_geoprivacy,
                        "location": "50.0,14.0",
                        "private_location": "50.1,14.1",
                    }
                )

                self.assertEqual(observation.latitude, 50.1)
                self.assertTrue(observation.is_located)
                self.assertFalse(observation.location_visibility)

    def test_obscured_observation_keeps_the_real_coordinates(self):
        # The point the public response carries is randomised, so the
        # record stores the curator-only coordinates instead - while
        # staying invisible to public renderings.
        observation = Observation.from_api(
            {
                **self.PAYLOAD,
                "geoprivacy": "obscured",
                "location": "50.0,14.0",
                "private_location": "50.1,14.1",
            }
        )

        self.assertEqual(observation.latitude, 50.1)
        self.assertEqual(observation.longitude, 14.1)
        self.assertTrue(observation.is_located)
        self.assertFalse(observation.location_visibility)

    def test_private_observation_keeps_the_real_coordinates(self):
        # A private observation publishes no coordinates at all, so
        # the curator-only ones are the only ones we can harvest.
        observation = Observation.from_api(
            {
                **self.PAYLOAD,
                "geoprivacy": "private",
                "location": None,
                "private_location": "50.2,14.2",
            }
        )

        self.assertEqual(observation.latitude, 50.2)
        self.assertEqual(observation.longitude, 14.2)
        self.assertTrue(observation.is_located)
        self.assertFalse(observation.location_visibility)

    def test_hidden_observation_without_access_is_not_located(self):
        # The observer did not grant the curator coordinate access, so
        # private_location is absent from the payload and the record
        # has to stay without a location rather than taking the
        # randomised public one.
        for geoprivacy in ("obscured", "private"):
            with self.subTest(geoprivacy=geoprivacy):
                observation = Observation.from_api(
                    {**self.PAYLOAD, "geoprivacy": geoprivacy}
                )

                self.assertIsNone(observation.latitude)
                self.assertIsNone(observation.longitude)
                self.assertFalse(observation.is_located)
                self.assertFalse(observation.location_visibility)

    def test_taxon_geoprivacy_is_kept_in_the_payload(self):
        # The raw payload reaches the database, so the second
        # geoprivacy stays inspectable there.
        observation = Observation.from_api(
            {**self.PAYLOAD, "taxon_geoprivacy": "obscured"}
        )

        self.assertEqual(
            observation.data["taxon_geoprivacy"], "obscured"
        )

    def test_from_api_without_taxon(self):
        observation = Observation.from_api(
            {**self.PAYLOAD, "taxon": None, "location": None}
        )

        self.assertIsNone(observation.taxon)
        self.assertIsNone(observation.latitude)
        self.assertIsNone(observation.longitude)


class ColResolutionTest(unittest.TestCase):

    ACCEPTED = {
        "id": "L3KM",
        "name": "Battus philenor",
        "authorship": "(Linnaeus, 1771)",
        "rank": "species",
        "code": "zoological",
        "status": "accepted",
        "datasetKey": 316321,
        "label": "Battus philenor (Linnaeus, 1771)",
        "labelHtml": "<i>Battus philenor</i> (Linnaeus, 1771)",
        "parentId": "8HD3P",
    }

    SYNONYM = {
        "id": "XXXXX",
        "name": "Papilio philenor",
        "rank": "species",
        "status": "synonym",
    }

    def test_matched(self):
        resolution = ColResolution.from_related_response([self.ACCEPTED])

        self.assertEqual(resolution.col_id, "L3KM")
        self.assertEqual(resolution.col_name, "Battus philenor")
        self.assertEqual(resolution.col_rank, "species")
        self.assertEqual(resolution.status, "matched")

    def test_first_accepted_wins(self):
        resolution = ColResolution.from_related_response(
            [self.SYNONYM, self.ACCEPTED]
        )

        self.assertEqual(resolution.col_id, "L3KM")
        self.assertEqual(resolution.status, "matched")

    def test_unmatched_without_accepted(self):
        resolution = ColResolution.from_related_response(
            [self.SYNONYM]
        )

        self.assertIsNone(resolution.col_id)
        self.assertIsNone(resolution.col_name)
        self.assertIsNone(resolution.col_rank)
        self.assertEqual(resolution.status, "unmatched")

    def test_unmatched_empty(self):
        resolution = ColResolution.from_related_response([])

        self.assertIsNone(resolution.col_id)
        self.assertEqual(resolution.status, "unmatched")

    def test_usage_from_api(self):
        usage = ColUsage.from_api(self.ACCEPTED)

        self.assertEqual(usage.id, "L3KM")
        self.assertEqual(usage.name, "Battus philenor")
        self.assertEqual(usage.authorship, "(Linnaeus, 1771)")
        self.assertEqual(usage.rank, "species")
        self.assertEqual(usage.status, "accepted")
        self.assertEqual(usage.label, "Battus philenor (Linnaeus, 1771)")


if __name__ == "__main__":
    unittest.main()
