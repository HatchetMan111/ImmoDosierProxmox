"""SQLAlchemy-Modelle (SQLite)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Object(Base):
    """Immobilie / Objekt (manuell angelegt oder aus ZVG/Import)."""

    __tablename__ = "objects"

    id = Column(Integer, primary_key=True)
    title = Column(String(255), nullable=False)
    address = Column(Text)          # Straße Nr, PLZ Ort
    street = Column(String(255))
    zip_code = Column(String(10))
    city = Column(String(120))
    lat = Column(Float)
    lon = Column(Float)
    property_type = Column(String(80))
    price = Column(Float)           # Kaufpreis / Angebotspreis (EUR)
    rent_monthly = Column(Float)    # monatliche Kaltmiete (EUR)
    traffic_value = Column(Float)   # Verkehrswert (EUR)
    aktenzeichen = Column(String(64))
    source_url = Column(Text)
    notes = Column(Text)
    status = Column(String(40), default="offen")  # offen | beobachtet | ...
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    auctions = relationship("Auction", back_populates="object")
    dossier_items = relationship(
        "DossierItem", back_populates="object", cascade="all, delete-orphan"
    )


class Auction(Base):
    """Zwangsversteigerungstermin aus dem ZVG-Portal."""

    __tablename__ = "auctions"
    __table_args__ = (
        UniqueConstraint("aktenzeichen", "source_url", name="uq_az_source"),
    )

    id = Column(Integer, primary_key=True)
    object_id = Column(Integer, ForeignKey("objects.id"), nullable=True)
    aktenzeichen = Column(String(64), index=True)
    court = Column(String(160))
    bundesland = Column(String(80))
    auction_date = Column(String(40))     # TT.MM.JJJJ, HH:MM (roh, Beweissicher)
    verkehrswert = Column(Float)
    address_snippet = Column(Text)
    source_url = Column(Text)
    raw_text = Column(Text)
    status = Column(String(40), default="neu")
    first_seen = Column(DateTime, default=utcnow)

    object = relationship("Object", back_populates="auctions")


class DossierItem(Base):
    """Ein Anreicherungs-Ergebnis zu einem Objekt."""

    __tablename__ = "dossier_items"

    id = Column(Integer, primary_key=True)
    object_id = Column(Integer, ForeignKey("objects.id"), nullable=False)
    kind = Column(String(60), nullable=False)   # geocode|umkreis|links|calc|error|...
    title = Column(String(255))
    source = Column(String(255))
    payload = Column(JSON)                       # freie Struktur
    fetched_at = Column(DateTime, default=utcnow)

    object = relationship("Object", back_populates="dossier_items")


class Subscription(Base):
    """ZVG-Abo: Bundesland oder Gericht (Teilstring-Match)."""

    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)   # bundesland | gericht
    value = Column(String(160), nullable=False)
    active = Column(Boolean, default=True)
    last_crawled_at = Column(DateTime)
    last_result_count = Column(Integer, default=0)
    last_error = Column(Text)
    created_at = Column(DateTime, default=utcnow)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    kind = Column(String(40), nullable=False)   # new_filing | auction_soon | value_below
    threshold_days = Column(Integer)            # für auction_soon
    threshold_value = Column(Float)             # für value_below
    active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)


class AlertLog(Base):
    __tablename__ = "alert_log"

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey("alert_rules.id"), nullable=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=True)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    sent_at = Column(DateTime)


class Setting(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, nullable=False)
    value_json = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Source(Base):
    """Nutzer-definierte Quelle (z. B. Immobilienportal via Firecrawl/HTTP).

    Rechtlich: bewusst leer per Vorgabe – KEIN Portal ist vordefiniert.
    Der Nutzer legt Quellen selbst an und ist für deren Rechtmäßigkeit
    verantwortlich (LEGAL.md, Bestätigungspflicht beim Anlegen).
    """

    __tablename__ = "sources"

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False)      # firecrawl | http
    url = Column(Text, nullable=False)             # Start-URL (Suchergebnisliste)
    api_key = Column(Text)                         # Firecrawl-Key (nur lokal!)
    interval_hours = Column(Integer, default=0)    # 0 = nur manuell
    active = Column(Boolean, default=True)
    last_run_at = Column(DateTime)
    last_result_count = Column(Integer, default=0)
    last_error = Column(Text)
    created_at = Column(DateTime, default=utcnow)


class Import(Base):
    __tablename__ = "imports"

    id = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)   # json | csv
    created_count = Column(Integer, default=0)
    payload = Column(JSON)
    created_at = Column(DateTime, default=utcnow)
