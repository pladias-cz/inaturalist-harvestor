"""Tests for iNaturalist observation pagination."""

import unittest
from datetime import datetime, timezone
from typing import Any, Mapping

from inaturalist_harvestor.clients.inaturalist import (
    MAX_PER_PAGE,
    InaturalistClient,
)
from inaturalist_harvestor.config import InaturalistSettings
from inaturalist_harvestor.http import HttpClient


def make_settings(per_page: int) -> InaturalistSettings:
    return InaturalistSettings(
        site_url="https://www.inaturalist.org",
        api_url="https://api.inaturalist.org/v2",
        project_id=183334,
        per_page=per_page,
        username="user",
        password="password",
        client_id="client-id",
        client_secret="client-secret",
    )


def page(ids: list[int], total: int) -> dict:
    return {
        "total_results": total,
        "results": [
            {"id": id_, "created_at": "2024-05-01T12:00:00Z"}
            for id_ in ids
        ],
    }


class StubHttpClient(HttpClient):
    """Records requests and replays canned page payloads."""

    def __init__(self, pages: list[Mapping[str, Any]]) -> None:
        super().__init__("stub-http-client")
        self._pages = list(pages)
        self.requests: list[dict] = []

    def get(  # type: ignore[override]
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Mapping[str, Any] | list[Any]:
        self.requests.append(
            {"url": url, "params": dict(params or {})}
        )

        if self._pages:
            return self._pages.pop(0)

        return {"total_results": 0, "results": []}


class IterObservationBatchesTest(unittest.TestCase):

    def make_client(
        self, pages: list[Mapping[str, Any]], per_page: int = 1000
    ) -> tuple[InaturalistClient, StubHttpClient]:
        http = StubHttpClient(pages)
        client = InaturalistClient(
            http,
            make_settings(per_page),
            request_delay=0,
            api_token="token",
        )
        return client, http

    def test_paginates_beyond_api_per_page_cap(self):
        # per_page=1000 is requested but the API caps pages at 200
        # records; the client must keep paginating nevertheless.
        client, http = self.make_client(
            [
                page(list(range(1, 201)), 405),
                page(list(range(201, 401)), 405),
                page(list(range(401, 406)), 405),
            ]
        )

        batches = list(client.iter_observation_batches())

        self.assertEqual(
            [len(batch) for batch in batches], [200, 200, 5]
        )
        self.assertEqual(len(http.requests), 3)

        # Every page is requested with the capped page size and an
        # advancing id_above cursor.
        self.assertEqual(
            [request["params"]["per_page"] for request in http.requests],
            [MAX_PER_PAGE] * 3,
        )
        self.assertEqual(
            [request["params"]["id_above"] for request in http.requests],
            [0, 200, 400],
        )
        for request in http.requests:
            self.assertEqual(request["params"]["order_by"], "id")
            self.assertEqual(request["params"]["order"], "asc")

    def test_stops_on_empty_page(self):
        client, http = self.make_client(
            [
                page(list(range(1, 201)), 200),
                page([], 0),
            ]
        )

        batches = list(client.iter_observation_batches())

        self.assertEqual([len(batch) for batch in batches], [200])
        self.assertEqual(len(http.requests), 2)

    def test_created_after_is_sent_as_date_filter(self):
        client, http = self.make_client([page([], 0)])

        created_after = datetime(
            2024, 5, 1, 12, 0, 0, tzinfo=timezone.utc
        )
        list(client.iter_observation_batches(created_after))

        self.assertEqual(
            http.requests[0]["params"]["created_d1"], "2024-05-01"
        )

    def test_captive_observations_are_filtered_out(self):
        # Captive/cultivated observations are no occurrence records of
        # a wild organism, so the harvest asks the API to exclude them.
        client, http = self.make_client([page([], 0)])

        list(client.iter_observation_batches())

        self.assertEqual(
            http.requests[0]["params"]["captive"], "false"
        )

    def test_updated_at_is_part_of_the_projection(self):
        # The bookkeeping of observations still present in the project
        # relies on a real updated_at; the v2 API only returns fields
        # which were explicitly requested.
        client, http = self.make_client([page([], 0)])

        list(client.iter_observation_batches())

        self.assertIn(
            "updated_at:!t", http.requests[0]["params"]["fields"]
        )

    def test_geoprivacy_is_part_of_the_projection(self):
        # Whether a location may be shown publicly is derived from
        # geoprivacy, and the v2 API only returns requested fields.
        client, http = self.make_client([page([], 0)])

        list(client.iter_observation_batches())

        self.assertIn(
            "geoprivacy:!t", http.requests[0]["params"]["fields"]
        )

    def test_taxon_geoprivacy_is_part_of_the_projection(self):
        # A threatened taxon obscures the location of an observation
        # which is open by itself, and that shows in
        # taxon_geoprivacy only: without it the randomised point would
        # be stored as a real one.
        client, http = self.make_client([page([], 0)])

        list(client.iter_observation_batches())

        self.assertIn(
            "taxon_geoprivacy:!t",
            http.requests[0]["params"]["fields"],
        )

    def test_private_location_is_part_of_the_projection(self):
        # The real coordinates of obscured and private observations
        # come in private_location only; the GeoJSON and ordinate
        # spellings of both are duplicates which are not requested.
        client, http = self.make_client([page([], 0)])

        list(client.iter_observation_batches())

        fields = http.requests[0]["params"]["fields"]

        self.assertIn("location:!t", fields)
        self.assertIn("private_location:!t", fields)
        self.assertNotIn("geojson", fields)
        self.assertNotIn("latitude:!t", fields)

    def test_hidden_observations_are_harvested_without_a_location(self):
        # An obscured observation whose real coordinates we are not
        # granted stays in the feed, just without a location; the
        # randomised public one must not be used for it.
        for geoprivacy, taxon_geoprivacy in (
            ("obscured", None),
            (None, "obscured"),
        ):
            with self.subTest(
                geoprivacy=geoprivacy,
                taxon_geoprivacy=taxon_geoprivacy,
            ):
                client, _ = self.make_client(
                    [
                        {
                            "total_results": 1,
                            "results": [
                                {
                                    "id": 1,
                                    "geoprivacy": geoprivacy,
                                    "taxon_geoprivacy": taxon_geoprivacy,
                                    "location": "50.0,14.0",
                                }
                            ],
                        }
                    ]
                )

                batches = list(client.iter_observation_batches())

                self.assertEqual([len(batch) for batch in batches], [1])
                self.assertFalse(batches[0][0].is_located)
                self.assertFalse(batches[0][0].location_visibility)

    def test_obscured_taxon_is_harvested_at_its_real_location(self):
        # The observation is open, the taxon hides it and the observer
        # trusts the project: the curator coordinates are stored, but
        # the location stays unpublished.
        client, _ = self.make_client(
            [
                {
                    "total_results": 1,
                    "results": [
                        {
                            "id": 1,
                            "geoprivacy": None,
                            "taxon_geoprivacy": "obscured",
                            "location": "50.0,14.0",
                            "private_location": "50.1,14.1",
                        }
                    ],
                }
            ]
        )

        observation = list(client.iter_observation_batches())[0][0]

        self.assertEqual(observation.latitude, 50.1)
        self.assertEqual(observation.longitude, 14.1)
        self.assertFalse(observation.location_visibility)

    def test_stuck_cursor_raises(self):
        # Pages fill the requested page size (2) so the loop keeps
        # paginating; the second page fails to advance the cursor.
        client, http = self.make_client(
            [
                page([10, 20], 4),
                page([15, 20], 4),  # cursor does not advance
            ],
            per_page=2,
        )

        with self.assertRaises(RuntimeError):
            list(client.iter_observation_batches())


if __name__ == "__main__":
    unittest.main()
