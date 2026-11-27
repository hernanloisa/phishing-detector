"""Tests for URL normalization.
The key test is test_same_url_different_spellings: the same legitimate URL written in different ways must produce exactly the same 
representation. This is the condition the instructor asked for, so the model cannot learn the URL format instead of phishing.
"""

import pytest
from core.urls import normalize

MERCADOLIBRE_SPELLINGS = [
    "https://www.mercadolibre.com.ar",
    "https://www.mercadolibre.com.ar/",
    "http://mercadolibre.com.ar",
    "mercadolibre.com.ar",
    "www.mercadolibre.com.ar",
    "HTTPS://WWW.MercadoLibre.com.ar/ofertas?utm=1#top",
    "https://www.mercadolibre.com.ar:443/categorias/celulares",
    "https://user:pass@www.mercadolibre.com.ar/",
    "  https://www.mercadolibre.com.ar.  ",
]


@pytest.mark.parametrize("url", MERCADOLIBRE_SPELLINGS)
def test_same_url_different_spellings(url):
    n = normalize(url)
    assert n.hostname == "mercadolibre.com.ar"
    assert n.registrable_domain == "mercadolibre.com.ar"
    assert n.suffix == "com.ar"
    assert n.subdomain == ""
    assert not n.is_ip


def test_deceptive_subdomain_is_kept():
    n = normalize("https://secure-login.paypal.com.verify-account.xyz/signin")
    assert n.hostname == "secure-login.paypal.com.verify-account.xyz"
    assert n.registrable_domain == "verify-account.xyz"
    assert n.subdomain == "secure-login.paypal.com"


def test_shared_hosting_is_its_own_domain():
    #github.io is in the private section of the Public Suffix List: every user site is a different registrable domain.
    n = normalize("https://attacker.github.io/login")
    assert n.registrable_domain == "attacker.github.io"
    assert n.suffix == "github.io"


def test_ip_address():
    n = normalize("http://192.168.0.10:8080/bank/login.php")
    assert n.is_ip
    assert n.hostname == "192.168.0.10"
    assert n.registrable_domain == "192.168.0.10"


def test_numbered_www_prefix():
    assert normalize("http://www2.example.com").hostname == "example.com"


def test_internationalized_domain_becomes_punycode():
    assert normalize("https://mercadolíbre.com").hostname.startswith("xn--")


@pytest.mark.parametrize("bad_input", ["", "   ", "http://", "https://[::1"])
def test_invalid_inputs_raise(bad_input):
    with pytest.raises(ValueError):
        normalize(bad_input)
