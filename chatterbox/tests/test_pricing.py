import pytest

from engine.paths import DEFAULT_PRICING
from engine.providers.base import Usage
from engine.providers.pricing import PricingTable, UnverifiedPricing


def test_mock_models_priced_like_real_ones_and_verified():
    t = PricingTable(DEFAULT_PRICING)
    haiku = t.get("mock-haiku")
    assert haiku.verified and haiku.stands_in_for == "claude-haiku-5-5"
    real = t.get("claude-haiku-5-5")
    assert (haiku.input, haiku.output, haiku.cache_read) == (real.input, real.output, real.cache_read)


def test_cost_math():
    t = PricingTable(DEFAULT_PRICING)
    p = t.get("mock-sonnet")  # $2 in / $10 out per MTok
    assert p.cost(Usage(input_tokens=1_000_000, output_tokens=100_000)) == pytest.approx(2.0 + 1.0)
    assert p.cost(Usage(cached_tokens=1_000_000)) == pytest.approx(0.10)
    stt = t.get("gpt-transcribe")
    assert stt.cost(Usage(audio_seconds=600)) == pytest.approx(0.045)
    assert p.estimate(100, 60, images=1) == pytest.approx(((100 + 480) * 2 + 60 * 10) / 1e6)


def test_unverified_price_refused_unless_allowed():
    t = PricingTable(DEFAULT_PRICING)
    assert "groq-llama-3.3-70b" in t.unverified()
    with pytest.raises(UnverifiedPricing):
        t.get("groq-llama-3.3-70b")
    t.allow_unverified = True
    assert t.get("groq-llama-3.3-70b").input == 0.59
