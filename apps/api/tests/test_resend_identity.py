"""Identity messages must be single-recipient, purpose-specific and private."""

from dataclasses import replace

import httpx
import pytest

from app.auth.models import Locale
from app.identity.delivery import DeliveryRequest, NullDeliveryTransport
from app.identity.models import IdentifierKind, IdentityTokenPurpose
from app.identity.resend import IdentityDeliveryError, ResendIdentityTransport
from app.main import create_app


@pytest.fixture
def pilot(settings):
    return settings.model_copy(
        update={
            "app_env": "staging",
            "resend_api_key": "test-key",
            "resend_from_email": "DamDam <access@mail.damdam.tel>",
            "identity_pilot_recipient": "hello@damdam.tel",
        }
    )


def message(purpose=IdentityTokenPurpose.AUTHENTICATE, locale=Locale.EN):
    return DeliveryRequest(
        IdentifierKind.EMAIL,
        "hello@damdam.tel",
        purpose,
        "secret_test_code-abcdefghijklmnopqrstuvwxyz",
        locale,
    )


@pytest.mark.parametrize("locale", list(Locale))
def test_purpose_and_privacy(monkeypatch, pilot, locale):
    sent = []

    def submit(url, **kwargs):
        assert url == "https://api.resend.com/emails"
        assert kwargs["headers"]["Authorization"] == "Bearer test-key"
        assert kwargs["timeout"] > 0
        sent.append(kwargs)
        return httpx.Response(200, json={"id": "provider-id"})

    monkeypatch.setattr(httpx, "post", submit)
    transport = ResendIdentityTransport(pilot)
    for purpose in IdentityTokenPurpose:
        transport.send(message(purpose, locale))
    assert len({item["json"]["subject"] for item in sent}) == 3
    for item in sent:
        body = item["json"]
        assert body["from"] == pilot.resend_from_email
        assert body["to"] == ["hello@damdam.tel"]
        assert message().token in body["text"] and message().token in body["html"]
        assert message().token not in body["subject"] + repr(item["headers"])
        assert "test-key" not in repr(body)
        assert ("partagez" if locale == Locale.FR else "share") in body["text"]


def test_pilot_is_restricted(monkeypatch, pilot):
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("unexpected send"))
    transport = ResendIdentityTransport(pilot)
    for change in (
        {"value": "someone@example.com"},
        {"kind": IdentifierKind.PHONE},
        {"value": "hello@damdam.tel,other@example.org"},
    ):
        with pytest.raises(IdentityDeliveryError):
            transport.send(replace(message(), **change))


@pytest.mark.parametrize("status", [401, 429, 500, 302, 200])
def test_errors_do_not_expose_tokens(monkeypatch, pilot, status):
    def fail(*a, **kw):
        return httpx.Response(status, text=message().token)

    monkeypatch.setattr(httpx, "post", fail)
    with pytest.raises(IdentityDeliveryError) as err:
        ResendIdentityTransport(pilot).send(message())
    assert message().token not in str(err.value)


def test_staging_requires_explicit_recipient(pilot):
    assert isinstance(
        create_app(settings=pilot).state.identity_transport, ResendIdentityTransport
    )
    pilot.identity_pilot_recipient = ""
    assert not pilot.pilot_login_allowed("hello@damdam.tel")
    assert isinstance(
        create_app(settings=pilot).state.identity_transport, NullDeliveryTransport
    )


def test_invited_address_can_only_receive_its_own_login(monkeypatch, pilot):
    invited = "tester@example.test"
    pilot.identity_pilot_invitees = frozenset({invited})
    sent = []

    def submit(url, **kw):
        sent.append(kw["json"]["to"])
        return httpx.Response(200, json={"id": "sent"})

    monkeypatch.setattr(httpx, "post", submit)
    transport = ResendIdentityTransport(pilot)
    transport.send(replace(message(), value=invited))
    for change in (
        {"value": "other@example.test"},
        {"value": invited, "purpose": IdentityTokenPurpose.RECOVER_ACCOUNT},
        {"value": invited, "purpose": IdentityTokenPurpose.VERIFY_IDENTIFIER},
    ):
        with pytest.raises(IdentityDeliveryError):
            transport.send(replace(message(), **change))
    assert sent == [[invited]]


def test_invitation_configuration_is_explicit(pilot):
    from pydantic import ValidationError

    from app.config import Settings

    cfg = pilot.model_dump()
    cfg["identity_pilot_invitees"] = ["invited@example.test"]
    assert Settings.model_validate(cfg).pilot_login_allowed("invited@example.test")
    for changes in (
        {"app_env": "test"},
        {"identity_pilot_credit_recipient": "someone-else@example.test"},
        {"identity_pilot_recipient": ""},
        {"identity_pilot_invitees": ["*@example.test"]},
        {"identity_pilot_invitees": ["two@example.test,three@example.test"]},
    ):
        with pytest.raises(ValidationError):
            Settings.model_validate(cfg | changes)


def test_numeric_code_delivery_keys_are_per_message(monkeypatch, pilot):
    sent = []

    def submit(url, **kwargs):
        sent.append(kwargs)
        return httpx.Response(200, json={"id": "provider-id"})

    monkeypatch.setattr(httpx, "post", submit)
    transport = ResendIdentityTransport(pilot)
    first = replace(message(), token="00123")
    transport.send(first)
    transport.send(first)
    transport.send(replace(message(), token="00123"))
    keys = [item["headers"]["Idempotency-Key"] for item in sent]
    assert keys[0] == keys[1] != keys[2]
    for item in sent:
        assert "00123" in item["json"]["text"]
        assert "5 minutes" in item["json"]["html"]
