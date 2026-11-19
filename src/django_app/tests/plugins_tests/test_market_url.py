"""The market address rules: what a SuperAdmin may add, and the one form it is stored and fetched in."""

import pytest
from epicstaff_plugin.contracts.market import MARKET_FILES
from plugins.exceptions import MarketError
from plugins.market.market_url import MAX_MARKET_URL_LENGTH, MarketUrl


def _refusal(text: str, allow_http: bool = False) -> MarketError:
    with pytest.raises(MarketError) as raised:
        MarketUrl.parse(text, allow_http=allow_http)
    return raised.value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://market.example", "https://market.example/"),
        ("https://Market.EXAMPLE/plugins", "https://market.example/plugins/"),
        ("  https://market.example/plugins/  ", "https://market.example/plugins/"),
        ("HTTPS://market.example:443/a/b", "https://market.example/a/b/"),
        ("https://market.example:8443/", "https://market.example:8443/"),
        ("https://bücher.example/", "https://xn--bcher-kva.example/"),
        ("https://market.example./", "https://market.example/"),
        ("https://203.0.113.9/m/", "https://203.0.113.9/m/"),
        ("https://[2001:DB8::1]/", "https://[2001:db8::1]/"),
        ("https://market.example/raw/main%20branch/", "https://market.example/raw/main%20branch/"),
    ],
)
def test_an_address_is_stored_in_one_normalized_form(text, expected):
    assert MarketUrl.parse(text, allow_http=False).base == expected


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("http://market.example/", "must start with https://"),
        ("file:///etc/passwd", "must start with https://"),
        ("ftp://market.example/", "must start with https://"),
        ("market.example/plugins", "must start with https://"),
        ("https://user:secret@market.example/", "user name or password"),
        ("https://user@market.example/", "user name or password"),
        ("https://market.example/?token=1", "query (?) or a fragment (#)"),
        ("https://market.example/?", "query (?) or a fragment (#)"),
        ("https://market.example/#top", "query (?) or a fragment (#)"),
        ("https:///plugins/", "has no host name"),
        ("https://market.example/a b/", "spaces or control characters"),
        ("https://market.example/\x00/", "spaces or control characters"),
        ("https://market.example/a/../b/", "without '.' or '..' segments"),
        ("https://market.example/a\\b/", "only URL path characters"),
        ("https://market.example:99999/", "not a valid URL"),
        ("https://exa_mple..com/", "is not valid"),
    ],
)
def test_an_address_breaking_a_rule_is_refused_with_a_sentence_naming_the_rule(text, words):
    refusal = _refusal(text)

    assert refusal.status_code == 400
    assert refusal.default_code == "market_url_refused"
    assert words in refusal.message
    assert refusal.message.endswith(".")


def test_the_length_limit_counts_both_sides():
    prefix = "https://market.example/"
    longest = prefix + "a" * (MAX_MARKET_URL_LENGTH - len(prefix) - 1) + "/"

    assert MarketUrl.parse(longest, allow_http=False).base == longest
    assert "longer than 2048 characters" in _refusal(longest + "a").message


def test_normalizing_cannot_push_an_address_over_the_limit():
    prefix = "https://market.example/"
    without_slash = prefix + "a" * (MAX_MARKET_URL_LENGTH - len(prefix))

    assert "longer than 2048 characters" in _refusal(without_slash).message


def test_plain_http_is_accepted_only_where_development_mode_allows_it():
    assert MarketUrl.parse("http://localhost:8000/m", allow_http=True).base == "http://localhost:8000/m/"
    assert MarketUrl.parse("http://market.example:80/", allow_http=True).base == "http://market.example/"
    assert "https:// or http://" in _refusal("ftp://market.example/", allow_http=True).message


def test_file_addresses_are_the_protocol_s_names_under_the_base():
    url = MarketUrl.parse("https://market.example/epicstaff", allow_http=False)

    assert url.file_url(MARKET_FILES["index"]) == "https://market.example/epicstaff/index.json"
    assert url.signature_url(MARKET_FILES["revocations"]) == (
        "https://market.example/epicstaff/revocations.json.minisig"
    )


def test_a_package_path_is_joined_under_the_base():
    url = MarketUrl.parse("https://market.example/epicstaff", allow_http=False)

    assert url.package_url("packages/weather/1.0.0+build.2.esplugin") == (
        "https://market.example/epicstaff/packages/weather/1.0.0+build.2.esplugin"
    )


@pytest.mark.parametrize(
    "path",
    [
        "../weather.esplugin",
        "packages/../../weather.esplugin",
        "/packages/weather.esplugin",
        "packages//weather.esplugin",
        "https://elsewhere.example/weather.esplugin",
        "packages/weather.esplugin?x=1",
        "packages/weather.esplugin#x",
        "packages/%2e%2e/weather.esplugin",
        "",
    ],
)
def test_a_package_path_that_could_leave_the_base_is_refused(path):
    url = MarketUrl.parse("https://market.example/epicstaff/", allow_http=False)

    with pytest.raises(MarketError) as raised:
        url.package_url(path)

    assert (raised.value.default_code, raised.value.status_code) == ("market_invalid", 502)
    assert [problem.loc for problem in raised.value.problems] == ["index.package.path"]
