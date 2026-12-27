from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(email IS NULL) = (password_hash IS NULL)", name="ck_users_complete_credentials"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint(
            "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')", name="ck_user_profiles_diet"
        ),
        CheckConstraint("budget_paise >= 0", name="ck_user_profiles_budget_paise"),
        CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) OR "
            "(latitude IS NOT NULL AND longitude IS NOT NULL AND address IS NOT NULL "
            "AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)",
            name="ck_user_profiles_address_coordinates",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    address: Mapped[str | None] = mapped_column(String(500))
    city: Mapped[str] = mapped_column(String(100))
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    budget_paise: Mapped[int]


class Restaurant(Base):
    __tablename__ = "restaurants"
    __table_args__ = (
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_restaurants_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_restaurants_longitude"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="ck_restaurants_rating"),
        CheckConstraint("price_band BETWEEN 1 AND 4", name="ck_restaurants_price_band"),
        Index("ix_restaurants_city_cuisine", "city", "cuisine"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    cuisine: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text)
    latitude: Mapped[float]
    longitude: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str] = mapped_column(String(100))
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice_level"),
        CheckConstraint("price_paise >= 0", name="ck_dishes_price_paise"),
        CheckConstraint("prep_minutes >= 0", name="ck_dishes_prep_minutes"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="ck_dishes_rating"),
        Index("ix_dishes_restaurant_id", "restaurant_id"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    name: Mapped[str] = mapped_column(String(200))
    veg_type: Mapped[str] = mapped_column(String(10))
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    price_paise: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint("budget_limit_paise >= 0", name="ck_carts_budget_limit"),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user_profiles.user_id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(BigInteger, default=0)
    budget_limit_paise: Mapped[int | None]
    dietary_order: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        CheckConstraint("quantity BETWEEN 1 AND 99", name="ck_cart_items_quantity"),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("carts.user_id", ondelete="CASCADE"), primary_key=True
    )
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class OrderConfirmation(Base):
    __tablename__ = "order_confirmations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("carts.user_id", ondelete="CASCADE"))
    cart_version: Mapped[int] = mapped_column(BigInteger)
    quote: Mapped[dict] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    challenge_id: Mapped[UUID | None]


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        Index("ix_orders_next_transition_at", "next_transition_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_profiles.user_id"))
    confirmation_id: Mapped[UUID] = mapped_column(ForeignKey("order_confirmations.id"), unique=True)
    restaurant_id: Mapped[str] = mapped_column(String(20))
    restaurant_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    subtotal_paise: Mapped[int] = mapped_column(BigInteger)
    delivery_fee_paise: Mapped[int]
    total_paise: Mapped[int] = mapped_column(BigInteger)
    eta_minutes: Mapped[int]
    delivery: Mapped[dict] = mapped_column(JSONB)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_transition_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrderItem(Base):
    __tablename__ = "order_items"

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    dish_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int]
    unit_price_paise: Mapped[int]


class OrderStatusEvent(Base):
    __tablename__ = "order_status_history"

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(20), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(250))


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_owner_updated", "user_id", "updated_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_profiles.user_id", ondelete="CASCADE"))
    turns: Mapped[list[list[dict]]] = mapped_column(JSONB, default=list)
    pending_approval: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    title: Mapped[str] = mapped_column(String(100), default="New chat", server_default="New chat")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    memory: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (Index("ix_conversation_messages_thread_sequence", "conversation_id", "sequence"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    data: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
