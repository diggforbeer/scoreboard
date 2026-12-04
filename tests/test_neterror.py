"""One readable line per kind of failed request (#317), from the real exception types."""

from __future__ import annotations

import socket

import pytest
import requests
from urllib3.exceptions import (
    ConnectTimeoutError,
    MaxRetryError,
    NameResolutionError,
    NewConnectionError,
    ReadTimeoutError,
)

from scoreboard.neterror import short_reason

URL = "https://api-web.nhle.com/v1/score/now"


def direct_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # ignore any proxy in the environment: hit the real network stack
    return session


def test_a_real_dns_failure_names_the_host_not_the_pool_repr():
    url = "https://scoreboard-test.invalid/v1/score/now"
    with pytest.raises(requests.RequestException) as caught:
        direct_session().get(url, timeout=3)
    assert short_reason(caught.value, url) == "DNS lookup failed for scoreboard-test.invalid"


def test_the_issues_own_error_chain_reads_as_dns():
    # the exact shape from the real board: ConnectionError(MaxRetryError(NameResolutionError))
    reason = NameResolutionError("api-web.nhle.com", object(), socket.gaierror(-3, "Temporary"))
    exc = requests.ConnectionError(MaxRetryError(None, URL, reason))
    assert short_reason(exc, URL) == "DNS lookup failed for api-web.nhle.com"


def test_a_refused_connection():
    # urllib3's NewConnectionError caused by the OS's ConnectionRefusedError, under a requests one
    # (a closed port times out rather than refuses in some sandboxes, so it is built by hand)
    new = NewConnectionError(None, "refused")
    new.__cause__ = ConnectionRefusedError(111, "Connection refused")
    exc = requests.ConnectionError(MaxRetryError(None, URL, new))
    assert short_reason(exc, URL) == "connection to api-web.nhle.com was refused"


def test_timeouts_are_told_apart():
    connect = requests.ConnectTimeout(MaxRetryError(None, URL, ConnectTimeoutError(None, "t")))
    read = requests.ReadTimeout(ReadTimeoutError(None, URL, "t"))
    assert short_reason(connect, URL) == "connecting to api-web.nhle.com timed out"
    assert short_reason(read, URL) == "api-web.nhle.com did not answer in time"
    assert short_reason(requests.Timeout("x"), URL) == "request to api-web.nhle.com timed out"


def test_an_http_error_says_the_status():
    response = requests.Response()
    response.status_code = 503
    exc = requests.HTTPError("503 Server Error: for url", response=response)
    assert short_reason(exc, URL) == "api-web.nhle.com answered HTTP 503"


def test_other_failures_still_get_one_short_line():
    assert short_reason(requests.exceptions.SSLError("bad cert"), URL) == (
        "secure connection to api-web.nhle.com failed"
    )
    assert short_reason(requests.ConnectionError("reset"), URL) == (
        "could not connect to api-web.nhle.com"
    )
    assert short_reason(requests.RequestException("odd"), URL) == (
        "request to api-web.nhle.com failed (RequestException)"
    )


def test_no_message_carries_an_object_address_or_a_pool_repr():
    reason = NameResolutionError("api-web.nhle.com", object(), socket.gaierror(-3, "x"))
    exc = requests.ConnectionError(MaxRetryError(None, URL, reason))
    text = short_reason(exc, URL)
    assert "0x" not in text and "Pool" not in text and "\n" not in text
