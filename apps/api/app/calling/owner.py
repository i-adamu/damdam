"""Private, single-use test grant. Never mounted on the consumer API."""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Self
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session, col, select

from app.auth.models import User, UserStatus, utc_now
from app.calling.margin import Cost, MarginGuard
from app.calling.models import AttemptState, CallAttempt
from app.calling.service import (
    CallAuthorizationError,
    CallAuthorizationService,
    CallPreview,
)
from app.catalog.market import PublicationStatus
from app.catalog.models import Product, ProductKind
from app.catalog.tariffs import DestinationKind, OriginKind, Tariff, TariffRate
from app.config import Settings
from app.identity.models import AccountIdentifier, IdentifierKind
from app.ledger.models import (
    AccountKind,
    Direction,
    JournalEntry,
    OwnerKind,
    Reservation,
    ReservationState,
)
from app.ledger.service import LedgerService, Posting

OWNER = "hello@damdam.tel"
INTENT = "damdam-owner-audio-01"
RETEST = "damdam-owner-audio-02"
GUEST = "damdam-invited-audio-01"
PRICE = Decimal("0.50")
EVIDENCE = (
    "2026-12-19 NG private pilot, SIP cap 0.30 plus 0.01 control and media allowance"
)


def _post_credit(
    session: Session, ledger: LedgerService, intent: str, user: User
) -> None:
    account = ledger.account(
        session,
        "USD",
        AccountKind.SERVICE_CREDIT,
        OwnerKind.USER,
        owner_user_id=user.id,
    )
    adjustment = ledger.account(session, "USD", AccountKind.ADJUSTMENT)
    ledger.post(
        session,
        intent + ":noncash",
        [
            Posting(adjustment, Direction.DEBIT, PRICE),
            Posting(account, Direction.CREDIT, PRICE),
        ],
    )
    session.flush()


def credit_verified_invitee(session: Session, cfg: Settings, user: User) -> None:
    """One noncash USD grant across logins, service restarts and call windows."""
    if (
        cfg.app_env != "staging"
        or cfg.identity_pilot_recipient != OWNER
        or not user.email
        or user.email == OWNER
        or cfg.identity_pilot_credit_recipient != user.email
        or cfg.identity_pilot_invitees != frozenset({user.email})
        or cfg.calling_live_routes_enabled
        or cfg.internet_dialer_enabled
        or cfg.telnyx_api_key
        or user.status != UserStatus.ACTIVE
    ):
        return
    if session.exec(
        select(JournalEntry.id).where(
            JournalEntry.business_event_id == GUEST + ":noncash"
        )
    ).first():
        return
    _verified_primary(session, user.id, user.email)
    _post_credit(session, LedgerService(), GUEST, user)


def _verified_primary(session: Session, user_id: UUID, email: str) -> None:
    identifier = session.exec(
        select(AccountIdentifier).where(
            AccountIdentifier.user_id == user_id,
            AccountIdentifier.kind == IdentifierKind.EMAIL,
            AccountIdentifier.value == email,
            col(AccountIdentifier.is_primary).is_(True),
        )
    ).first()
    if not identifier or not identifier.verified_at:
        raise CallAuthorizationError("pilot_unavailable")


class OwnerPilot:
    def __init__(
        self,
        owner: UUID,
        number: str,
        caller: str,
        expiry: datetime,
        *,
        retest: bool = False,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.owner, self.number, self.caller = owner, number, caller
        self.email = OWNER
        self.sku = INTENT
        self.intent = RETEST if retest else INTENT
        self.expiry, self.clock = expiry, clock
        self.ledger = LedgerService(clock=clock)
        self.authorization = CallAuthorizationService(
            self.ledger,
            clock=clock,
            max_call_seconds=30,
            route_enabled=True,
            margin_guard=MarginGuard(
                routes=(
                    Cost(
                        prefix=number,
                        currency="USD",
                        evidence=EVIDENCE,
                        expires_at=expiry,
                        fee_fraction=Decimal(0),
                        minute_cost=Decimal("0.31"),
                        setup_cost=Decimal(0),
                    ),
                )
            ),
        )

    @classmethod
    def for_invitee(
        cls,
        session: Session,
        settings: Settings,
        user_id: UUID,
        number: str,
        caller: str,
        expiry: datetime,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> Self:
        """One verified participant, bound by server configuration, never a request."""
        user = session.get(User, user_id)
        if (
            settings.app_env != "staging"
            or settings.identity_pilot_recipient != OWNER
            or settings.calling_live_routes_enabled
            or settings.internet_dialer_enabled
            or settings.telnyx_api_key
            or not user
            or not user.email
            or user.email == OWNER
            or settings.identity_pilot_credit_recipient != user.email
            or settings.identity_pilot_invitees != frozenset({user.email})
        ):
            raise CallAuthorizationError("pilot_unavailable")
        pilot = cls(user.id, number, caller, expiry, clock=clock)
        pilot.intent = pilot.sku = GUEST
        pilot.email = user.email
        pilot.check(user, number)
        pilot._verify_guest(session)
        return pilot

    def _verify_guest(self, session: Session) -> None:
        if self.intent != GUEST:
            return
        _verified_primary(session, self.owner, self.email)

    def check(self, user: User, destination: str) -> None:
        now = self.clock()
        if (
            user.id != self.owner
            or user.status != UserStatus.ACTIVE
            or user.email != self.email
            or destination != self.number
            or self.number == self.caller
            or not self.caller.startswith("+234")
            or not self.number.startswith("+234")
            or not now < self.expiry <= now + timedelta(hours=1)
        ):
            raise CallAuthorizationError("pilot_unavailable")

    def _lock(self, session: Session) -> None:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": INTENT},
        )

    def _check_attempt(self, session: Session) -> None:
        if (
            session.exec(
                select(CallAttempt).where(CallAttempt.idempotency_key == self.intent)
            ).first()
            is not None
        ):
            raise CallAuthorizationError("pilot_spent")
        if self.intent == RETEST:
            previous = session.exec(
                select(CallAttempt)
                .join(Reservation, Reservation.id == CallAttempt.reservation_id)  # type: ignore[arg-type]
                .where(
                    CallAttempt.idempotency_key == INTENT,
                    CallAttempt.owner_user_id == self.owner,
                    CallAttempt.e164_destination == self.number,
                    CallAttempt.identity_e164 == self.caller,
                    CallAttempt.state == AttemptState.COMPLETED,
                    CallAttempt.currency == "USD",
                    CallAttempt.max_charge_amount == PRICE,
                    Reservation.state == ReservationState.SETTLED,
                )
            ).first()
            if previous is None or not previous.grant_consumed_at:
                raise CallAuthorizationError("pilot_unavailable")

    def prepare(self, session: Session, user: User) -> None:
        self.credit(session, user)
        product = session.exec(select(Product).where(Product.sku == self.sku)).first()
        now = self.clock()
        if product is None:
            product = Product(
                sku=self.sku, name="Private pilot only", kind=ProductKind.VOICE
            )
            session.add(product)
            session.flush()
            tariff = Tariff(
                product_id=product.id,
                currency="USD",
                version=1,
                status=PublicationStatus.PUBLISHED,
                effective_from=now,
                effective_to=self.expiry,
                evidence_reference=EVIDENCE,
                verified_at=now,
            )
            session.add(tariff)
            session.flush()
            session.add(
                TariffRate(
                    tariff_id=tariff.id,
                    origin_kind=OriginKind.INTERNET,
                    destination_country="NG",
                    destination_kind=DestinationKind.MOBILE,
                    per_minute_amount=PRICE,
                    setup_amount=Decimal(0),
                    minimum_seconds=60,
                    increment_seconds=60,
                )
            )
            session.flush()
        self.quote(session, user, self.number)

    def credit(self, session: Session, user: User) -> None:
        """A stable journal reference prevents another grant on relay restart."""
        self.check(user, self.number)
        self._lock(session)
        self._check_attempt(session)
        self._verify_guest(session)
        _post_credit(session, self.ledger, self.intent, user)

    def quote(self, session: Session, user: User, destination: str) -> CallPreview:
        self.check(user, destination)
        self._verify_guest(session)
        self._check_attempt(session)
        view = self.authorization.preview(session, user, destination, currency="USD")
        if (
            view.max_seconds != 30
            or view.max_charge_amount != PRICE
            or view.rate_per_minute_amount != PRICE
            or view.setup_amount != 0
            or view.available_amount != PRICE
            or not view.fundable
        ):
            raise CallAuthorizationError("pilot_quote_changed")
        return view

    def claim(self, session: Session, user: User, destination: str) -> CallAttempt:
        self._lock(session)
        self.quote(session, user, destination)
        attempt = self.authorization.authorize(
            session,
            user,
            self.number,
            currency="USD",
            identity_e164=self.caller,
            idempotency_key=self.intent,
        )
        tariff = session.get(Tariff, attempt.tariff_id)
        product = session.get(Product, tariff.product_id) if tariff else None
        if (
            not product
            or product.sku != self.sku
            or attempt.max_charge_amount != PRICE
            or attempt.max_seconds != 30
            or attempt.rate_minimum_seconds != 60
            or attempt.rate_increment_seconds != 60
            or attempt.rate_setup_amount != 0
            or attempt.rate_per_minute_amount != PRICE
        ):
            raise CallAuthorizationError("pilot_quote_changed")
        self.authorization.start(session, user, attempt.id)
        return attempt
