"""Tests for the lexical features of the model."""

import pandas as pd
import pytest

from core.dataset import build
from core.features import FEATURE_COLUMNS, entropy, extract_frame, extract_one

@pytest.mark.parametrize("url", [
    "https://www.mercadolibre.com.ar",
    "http://mercadolibre.com.ar/ofertas?x=1",
    "MercadoLibre.com.ar",
])
def test_same_site_same_features(url):
    # The format shortcut cannot come back: every spelling gives the same features.
    assert extract_one(url) == extract_one("mercadolibre.com.ar")


def test_brand_on_its_own_domain_is_not_suspicious():
    f = extract_one("https://www.paypal.com")
    assert f["brand_in_name"] == 1
    assert f["brand_not_registrable"] == 0


def test_brand_in_subdomain_of_other_domain_is_suspicious():
    format = extract_one("http://login.paypal.com.verify-account.xyz/signin")
    assert format["brand_not_registrable"] == 1
    assert format["n_suspicious_words"] >= 2  # login, verify, account
    assert format["n_subdomains"] == 3
    assert format["tld"] == "xyz"


def test_shared_hosting_only_exposes_the_public_tld():
    web_app = extract_one("https://myapp.web.app")
    firebase = extract_one("https://myapp.firebaseapp.com")
    assert web_app["tld"] == "app" and firebase["tld"] == "com"
    # Apart from the TLD, the platform is invisible to the model.
    assert {key: value for key, value in web_app.items() if key != "tld"} == \
           {key: value for key, value in firebase.items() if key != "tld"}


def test_ip_and_punycode():
    assert extract_one("http://192.168.0.10/x")["is_ip"] == 1
    assert extract_one("http://192.168.0.10/x")["tld"] == "ip"
    assert extract_one("https://mercadolíbre.com")["is_punycode"] == 1


def test_entropy():
    assert entropy("") == 0.0
    assert entropy("aaaa") == 0.0
    assert entropy("abcd") == pytest.approx(2.0)


def test_frame_matches_single_extraction():
    dataframe, _ = build(pd.Series(["https://www.paypal.com", "http://a1.secure-bank.top/x"]),
                  pd.Series([0, 1]), source="test")
    frame = extract_frame(dataframe)
    assert list(frame.columns) == FEATURE_COLUMNS
    for i, host in enumerate(dataframe["hostname"]):
        assert frame.iloc[i].to_dict() == extract_one(host)


def test_argentine_brand_on_and_off_its_domain():
    assert extract_one("https://onlinebanking.bancogalicia.com.ar")["brand_not_registrable"] == 0
    assert extract_one("https://www.afip.gob.ar")["brand_not_registrable"] == 0
    format = extract_one("http://galicia-seguridad.xyz/login")
    assert format["brand_in_name"] == 1 and format["brand_not_registrable"] == 1


@pytest.mark.parametrize("url", [
    "https://www.google.com.ar",            # country domain: label is exactly the brand
    "https://login.microsoftonline.com",    # official label
    "https://outlook.office365.com",        # two brands, both official
    "https://console.aws.amazon.com",
])
def test_brand_on_official_domains(url):
    assert extract_one(url)["brand_not_registrable"] == 0


def test_combosquatting_is_suspicious():
    # The brand is inside a domain registered by someone else.
    assert extract_one("https://paypal-secure-login.com")["brand_not_registrable"] == 1
    assert extract_one("https://mercadopago-verificar.com")["brand_not_registrable"] == 1
