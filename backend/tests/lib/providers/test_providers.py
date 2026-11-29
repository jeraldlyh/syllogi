from db.models.recommendation import RecommendationProvider
from lib.providers import get_recommendation_provider
from lib.providers.recommendation.lastfm import LastFMRecommendationProvider
from lib.providers.recommendation.listenbrainz import ListenBrainzRecommendationProvider


def test_lastfm_routes_to_lastfm():
    provider = get_recommendation_provider(RecommendationProvider.lastfm)

    assert isinstance(provider, LastFMRecommendationProvider)


def test_listenbrainz_routes_to_listenbrainz():
    provider = get_recommendation_provider(RecommendationProvider.listenbrainz)

    assert isinstance(provider, ListenBrainzRecommendationProvider)
