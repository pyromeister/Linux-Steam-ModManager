"""Tests for lsmm.core.utils — game lookup helpers."""

import pytest

from lsmm.core.utils import find_game_by_nexus_domain


class TestFindGameByNexusDomain:
    def test_known_domain_returns_slug(self):
        # Skyrim SE is a bundled profile — nexus_domain "skyrimspecialedition"
        assert find_game_by_nexus_domain("skyrimspecialedition") == "skyrim_se"

    def test_domain_lookup_case_insensitive(self):
        assert find_game_by_nexus_domain("SkyrimSpecialEdition") == "skyrim_se"

    def test_inzoi_domain_returns_inzoi_slug(self):
        # inZOI profile added with nexus_domain "inzoi"
        assert find_game_by_nexus_domain("inzoi") == "inzoi"

    def test_unknown_domain_returns_none(self):
        assert find_game_by_nexus_domain("totallymadeupgamethatdoesnotexist") is None

    def test_empty_domain_returns_none(self):
        assert find_game_by_nexus_domain("") is None
