from datetime import datetime
from typing import Any
from sqlalchemy import create_engine, ForeignKey, Index, String, Text, Float, Integer, DateTime, Boolean, JSON, UniqueConstraint, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, Session
from ..core.config import settings


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    settings: Mapped["UserSettings | None"] = relationship(back_populates="user", cascade="all, delete-orphan", uselist=False)
    browser_credentials: Mapped[list["BrowserCredential"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    drizby_connection: Mapped["DrizbyConnection | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    model: Mapped[str] = mapped_column(String(200), default="thinkingmachines/inkling-2-mini")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    user: Mapped["User"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", cascade="all, delete-orphan")
    python_executions: Mapped[list["PythonExecution"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    browser_actions: Mapped[list["BrowserAction"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    documents: Mapped[list["DocumentAsset"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text, default="")
    reasoning_content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="complete")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    conversation: Mapped["Conversation"] = relationship(back_populates="messages")
    attachments: Mapped[list["MessageAttachment"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="MessageAttachment.id",
    )
    browser_actions: Mapped[list["BrowserAction"]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )
    documents: Mapped[list["DocumentAsset"]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class MessageAttachment(Base):
    __tablename__ = "message_attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(40))
    data_url: Mapped[str] = mapped_column(Text)
    message: Mapped["Message"] = relationship(back_populates="attachments")


class PythonExecution(Base):
    __tablename__ = "python_executions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20), default="assistant", server_default="assistant")
    language: Mapped[str] = mapped_column(String(20), default="python", server_default="python")
    outputs: Mapped[str] = mapped_column(Text, default="[]")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    conversation: Mapped["Conversation"] = relationship(back_populates="python_executions")


class BrowserAction(Base):
    __tablename__ = "browser_actions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    url: Mapped[str] = mapped_column(String(2048), default="")
    title: Mapped[str] = mapped_column(String(500), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    screenshot: Mapped[str] = mapped_column(Text, default="")
    pdf: Mapped[str] = mapped_column(Text, default="")
    download_filename: Mapped[str] = mapped_column(String(255), default="")
    download_path: Mapped[str] = mapped_column(String(500), default="")
    download_size: Mapped[int] = mapped_column(Integer, default=0)
    download_media_type: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    conversation: Mapped["Conversation"] = relationship(back_populates="browser_actions")
    message: Mapped["Message"] = relationship(back_populates="browser_actions")


class DocumentAsset(Base):
    __tablename__ = "document_assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    storage_path: Mapped[str] = mapped_column(String(500), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    conversation: Mapped["Conversation"] = relationship(back_populates="documents")
    message: Mapped["Message | None"] = relationship(back_populates="documents")


class UserSettings(Base):
    __tablename__ = "user_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    preferred_model: Mapped[str] = mapped_column(String(200), default="thinkingmachines/inkling-2-mini")
    temperature: Mapped[float] = mapped_column(Float, default=1.0)
    top_p: Mapped[float] = mapped_column(Float, default=1.0)
    max_tokens: Mapped[int] = mapped_column(Integer, default=16384)
    reasoning_effort: Mapped[str] = mapped_column(String(20), default="medium")
    theme: Mapped[str] = mapped_column(String(20), default="light")
    local_browser_origins: Mapped[list[str]] = mapped_column(JSON, default=list)
    drizby_auto_approve_dashboards: Mapped[bool] = mapped_column(Boolean, default=False)
    user: Mapped["User"] = relationship(back_populates="settings")


class BrowserCredential(Base):
    __tablename__ = "browser_credentials"
    __table_args__ = (
        UniqueConstraint("user_id", "origin", "label", name="uq_browser_credential_user_origin_label"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    origin: Mapped[str] = mapped_column(String(500))
    label: Mapped[str] = mapped_column(String(120))
    encrypted_username: Mapped[str] = mapped_column(Text)
    encrypted_password: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    user: Mapped["User"] = relationship(back_populates="browser_credentials")


class DrizbyConnection(Base):
    __tablename__ = "drizby_connections"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    client_id: Mapped[str] = mapped_column(String(255))
    redirect_uri: Mapped[str] = mapped_column(String(1000), default="")
    public_url: Mapped[str] = mapped_column(String(1000), default="")
    encrypted_access_token: Mapped[str] = mapped_column(Text)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    granted_scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )
    user: Mapped["User"] = relationship(back_populates="drizby_connection")


class DrizbyOAuthState(Base):
    __tablename__ = "drizby_oauth_states"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(255))
    redirect_uri: Mapped[str] = mapped_column(String(1000))
    internal_url: Mapped[str] = mapped_column(String(1000))
    public_url: Mapped[str] = mapped_column(String(1000))
    encrypted_code_verifier: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DrizbyDashboardDraft(Base):
    __tablename__ = "drizby_dashboard_drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(300), default="")
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    drizby_page_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PremiumEntitlement(Base):
    __tablename__ = "premium_entitlements"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SystemModel(Base):
    __tablename__ = "system_models"
    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(300), default="")
    api_url: Mapped[str] = mapped_column(String(1000))
    encrypted_api_key: Mapped[str] = mapped_column(Text)
    supports_images: Mapped[bool] = mapped_column(Boolean, default=False)
    tier: Mapped[str] = mapped_column(String(20), default="premium")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SharedSkill(Base):
    __tablename__ = "shared_skills"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(400), default="")
    content: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


engine = create_engine(settings.database_url, connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {})
Base.metadata.create_all(engine)
with engine.begin() as connection:
    columns = {column["name"] for column in inspect(connection).get_columns("python_executions")}
    if "source" not in columns:
        connection.execute(text(
            "ALTER TABLE python_executions ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'legacy'"
        ))
    if "language" not in columns:
        connection.execute(text(
            "ALTER TABLE python_executions ADD COLUMN language VARCHAR(20) NOT NULL DEFAULT 'python'"
        ))
    browser_columns = {
        column["name"] for column in inspect(connection).get_columns("browser_actions")
    }
    for column, definition in (
        ("download_filename", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("download_path", "VARCHAR(500) NOT NULL DEFAULT ''"),
        ("download_size", "INTEGER NOT NULL DEFAULT 0"),
        ("download_media_type", "VARCHAR(120) NOT NULL DEFAULT ''"),
    ):
        if column not in browser_columns:
            connection.execute(text(
                f"ALTER TABLE browser_actions ADD COLUMN {column} {definition}"
            ))
    settings_columns = {
        column["name"] for column in inspect(connection).get_columns("user_settings")
    }
    if "local_browser_origins" not in settings_columns:
        connection.execute(text(
            "ALTER TABLE user_settings ADD COLUMN local_browser_origins JSON NOT NULL DEFAULT '[]'"
        ))
    if "drizby_auto_approve_dashboards" not in settings_columns:
        connection.execute(text(
            "ALTER TABLE user_settings ADD COLUMN drizby_auto_approve_dashboards BOOLEAN NOT NULL DEFAULT 0"
        ))
    drizby_connection_columns = {
        column["name"] for column in inspect(connection).get_columns("drizby_connections")
    }
    for column in ("redirect_uri", "public_url"):
        if column not in drizby_connection_columns:
            connection.execute(text(
                f"ALTER TABLE drizby_connections ADD COLUMN {column} VARCHAR(1000) NOT NULL DEFAULT ''"
            ))
    if "granted_scopes" not in drizby_connection_columns:
        connection.execute(text(
            "ALTER TABLE drizby_connections ADD COLUMN granted_scopes JSON NOT NULL DEFAULT '[]'"
        ))
    if connection.dialect.name != "sqlite":
        action_column = next(
            column for column in inspect(connection).get_columns("browser_actions")
            if column["name"] == "action"
        )
        if getattr(action_column["type"], "length", 0) < 40:
            connection.execute(text(
                "ALTER TABLE browser_actions ALTER COLUMN action TYPE VARCHAR(40)"
            ))


def get_db():
    with Session(engine) as session:
        yield session
