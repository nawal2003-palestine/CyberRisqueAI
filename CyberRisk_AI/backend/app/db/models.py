"""Database tables (SQLAlchemy). Works with PostgreSQL (Docker) and SQLite (tests)."""
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Assessment(Base):
    __tablename__ = "assessments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    config_yaml: Mapped[str] = mapped_column(Text)            # Detailed Prompt part A (frozen copy)
    instructions: Mapped[str] = mapped_column(Text)           # Detailed Prompt part B (frozen copy)
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(40), default="created")
    current_stage: Mapped[str] = mapped_column(String(40), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    information_gaps: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

    documents = relationship("Document", back_populates="assessment", cascade="all, delete-orphan")


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    ocr_pages: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    assessment = relationship("Assessment", back_populates="documents")
    pages = relationship("Page", cascade="all, delete-orphan", order_by="Page.page_number")


class Page(Base):
    __tablename__ = "pages"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    ocr: Mapped[bool] = mapped_column(Boolean, default=False)


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    index: Mapped[int] = mapped_column(Integer)
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)


class Fact(Base):
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    chunk_id: Mapped[int] = mapped_column(Integer, nullable=True)
    type: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    related_asset: Mapped[str] = mapped_column(String(255), default="")
    asset_category: Mapped[str] = mapped_column(String(50), default="")
    confidence: Mapped[str] = mapped_column(String(20))
    quote: Mapped[str] = mapped_column(Text)
    document: Mapped[str] = mapped_column(String(255))
    page: Mapped[int] = mapped_column(Integer)
    evidence_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    match_score: Mapped[float] = mapped_column(Float, default=0)
    duplicate_of: Mapped[int] = mapped_column(Integer, nullable=True)
    asset_code: Mapped[str] = mapped_column(String(10), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")   # pending | accepted | rejected


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(10))          # A01, A02...
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(50), default="")
    criticality: Mapped[str] = mapped_column(String(20), default="")
    confidentiality: Mapped[str] = mapped_column(String(10), default="")
    integrity: Mapped[str] = mapped_column(String(10), default="")
    availability: Mapped[str] = mapped_column(String(10), default="")
    justification: Mapped[str] = mapped_column(Text, default="")
    fact_ids: Mapped[list] = mapped_column(JSON, default=list)


class Risk(Base):
    __tablename__ = "risks"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(12))          # RS-001...
    asset_code: Mapped[str] = mapped_column(String(10))
    threat_actor: Mapped[str] = mapped_column(String(255))
    threat_event: Mapped[str] = mapped_column(String(255))
    vulnerability: Mapped[str] = mapped_column(Text)
    scenario: Mapped[str] = mapped_column(Text)
    consequences: Mapped[list] = mapped_column(JSON, default=list)
    cia_affected: Mapped[list] = mapped_column(JSON, default=list)
    likelihood: Mapped[int] = mapped_column(Integer)
    likelihood_justification: Mapped[str] = mapped_column(Text, default="")
    impact: Mapped[int] = mapped_column(Integer)
    impact_justification: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[str] = mapped_column(String(20), default="")
    acceptable: Mapped[bool] = mapped_column(Boolean, default=False)
    evaluation: Mapped[str] = mapped_column(Text, default="")
    deadline_days: Mapped[int] = mapped_column(Integer, nullable=True)
    evidence_fact_ids: Mapped[list] = mapped_column(JSON, default=list)
    validation_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | validated | rejected
    analyst_comment: Mapped[str] = mapped_column(Text, default="")


class Treatment(Base):
    __tablename__ = "treatments"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    risk_code: Mapped[str] = mapped_column(String(12))
    option: Mapped[str] = mapped_column(String(20))
    controls: Mapped[list] = mapped_column(JSON, default=list)   # [{ref, title, rationale}]
    action_summary: Mapped[str] = mapped_column(Text, default="")
    residual_likelihood: Mapped[int] = mapped_column(Integer)
    residual_impact: Mapped[int] = mapped_column(Integer)
    residual_score: Mapped[int] = mapped_column(Integer, default=0)
    residual_level: Mapped[str] = mapped_column(String(20), default="")
    residual_justification: Mapped[str] = mapped_column(Text, default="")
    secondary_risks: Mapped[list] = mapped_column(JSON, default=list)
    risk_owner: Mapped[str] = mapped_column(String(120), default="")
    action_owner: Mapped[str] = mapped_column(String(120), default="")
    priority: Mapped[str] = mapped_column(String(10), default="")
    deadline_days: Mapped[int] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="Proposed")
    validation_status: Mapped[str] = mapped_column(String(20), default="pending")
    warnings: Mapped[list] = mapped_column(JSON, default=list)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(Integer)
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str] = mapped_column(String(30))
    field: Mapped[str] = mapped_column(String(60))
    old_value: Mapped[str] = mapped_column(Text, default="")
    new_value: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LLMCall(Base):
    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(100))
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0)
    response_chars: Mapped[int] = mapped_column(Integer, default=0)
    duration_s: Mapped[float] = mapped_column(Float, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
