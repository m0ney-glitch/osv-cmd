from sqlalchemy import Column, Integer, String, Float, Boolean, Text, DateTime, JSON, ForeignKey
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from ..database import Base


# ═══════════════════════ AUTH ═══════════════════════
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    login_id = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=False)
    role = Column(String(20), default="admin")
    is_active = Column(Boolean, default=True)
    is_2fa_enabled = Column(Boolean, default=False)
    totp_secret = Column(String(255), nullable=True)
    recovery_phrase = Column(String(255), nullable=True)
    autopilot_enabled = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


# ═══════════════════════ CLIENTS ═══════════════════════
class Client(Base):
    __tablename__ = "clients"
    id = Column(Integer, primary_key=True, index=True)
    login_id = Column(String(50), unique=True, nullable=True, index=True)
    portal_password_hash = Column(String(255), nullable=True)
    portal_enabled = Column(Boolean, default=False)
    name = Column(String(255), nullable=False)
    industry = Column(String(100))
    website = Column(String(255))
    billing_address = Column(Text)
    status = Column(String(50), default="active")
    tier = Column(String(50), default="growth")
    mrr = Column(Float, default=0.0)
    at_risk = Column(Boolean, default=False)
    risk_factors = Column(JSON, default=list)
    notes = Column(Text, nullable=True)
    onboarding_progress = Column(Integer, default=0)
    contract_end = Column(DateTime, nullable=True)
    contract_start = Column(DateTime, nullable=True)
    custom_kpis = Column(JSON, nullable=True)
    primary_contact_name = Column(String(255), nullable=True)
    primary_contact_email = Column(String(255), nullable=True)
    location_region = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)
    location_city = Column(String(100), nullable=True)
    languages = Column(JSON, default=list)
    health_score = Column(Float, default=80.0)
    csat_score = Column(Float, default=80.0)
    sla_compliance = Column(Float, default=100.0)
    churn_risk = Column(String(10), default="low")  # low, medium, high
    health_last_calc = Column(DateTime, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    contacts = relationship("ClientContact", back_populates="client", cascade="all, delete-orphan")


class ClientContact(Base):
    __tablename__ = "client_contacts"
    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"))
    name = Column(String(255), nullable=False)
    email = Column(String(255))
    phone = Column(String(50))
    role = Column(String(100))
    is_primary = Column(Boolean, default=False)
    client = relationship("Client", back_populates="contacts")


# ═══════════════════════ TALENT ═══════════════════════
class Talent(Base):
    __tablename__ = "talent"
    id = Column(Integer, primary_key=True, index=True)
    login_id = Column(String(50), unique=True, nullable=True, index=True)
    portal_password_hash = Column(String(255), nullable=True)
    portal_enabled = Column(Boolean, default=False)
    full_name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False)
    phone = Column(String(50))
    avatar_initials = Column(String(5))
    profile_photo = Column(Text, nullable=True)  # base64 encoded image
    bio = Column(Text, nullable=True)
    location_region = Column(String(100))
    location_country = Column(String(100))
    location_city = Column(String(100))
    timezone = Column(String(50))
    status = Column(String(20), default="active")
    presence = Column(String(20), default="offline")  # online, busy, away, offline
    last_seen_at = Column(DateTime, nullable=True)
    role = Column(String(100))
    department = Column(String(100))
    hourly_rate = Column(Float, default=0.0)
    currency = Column(String(3), default="USD")
    skills = Column(JSON, default=list)
    certifications = Column(JSON, default=list)
    languages = Column(JSON, default=list)
    weekly_capacity_hours = Column(Float, default=40.0)
    internet_mbps = Column(Float, nullable=True)
    start_date = Column(DateTime, nullable=True)
    contract_type = Column(String(50), default="contractor")
    probation_end = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)
    overall_score = Column(Float, default=70.0)
    quality_score = Column(Float, default=70.0)
    productivity_score = Column(Float, default=70.0)
    reliability_score = Column(Float, default=70.0)
    communication_score = Column(Float, default=70.0)
    current_utilization = Column(Float, default=0.0)
    burnout_risk = Column(String(10), default="low")
    churn_risk = Column(String(10), default="low")
    trend_30d = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class TalentAssignment(Base):
    __tablename__ = "talent_assignments"
    id = Column(Integer, primary_key=True)
    talent_id = Column(Integer, ForeignKey("talent.id"))
    client_id = Column(Integer, ForeignKey("clients.id"))
    role_on_account = Column(String(100))
    hours_per_week = Column(Float, default=0.0)
    start_date = Column(DateTime)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ TIME TRACKING ═══════════════════════
class TimeLog(Base):
    """Tracks online hours per day for talent and staff"""
    __tablename__ = "time_logs"
    id = Column(Integer, primary_key=True)
    user_type = Column(String(20))  # talent, staff
    user_id = Column(Integer)
    session_start = Column(DateTime(timezone=True), server_default=func.now())
    session_end = Column(DateTime, nullable=True)
    duration_minutes = Column(Integer, default=0)
    date = Column(String(10))  # YYYY-MM-DD for easy grouping
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ TASKS ═══════════════════════
class Task(Base):
    __tablename__ = "tasks"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True)
    talent_id = Column(Integer, ForeignKey("talent.id"), nullable=True)
    sop_id = Column(Integer, ForeignKey("sops.id"), nullable=True)
    task_sop = Column(Text, nullable=True)
    priority = Column(String(20), default="medium")
    status = Column(String(20), default="pending")
    due_date = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    time_spent_minutes = Column(Integer, default=0)
    quality_rating = Column(Float, nullable=True)
    ai_assigned = Column(Boolean, default=False)
    # Ownership tracking
    created_by_type = Column(String(20), nullable=True)  # admin, staff, talent
    created_by_id = Column(Integer, nullable=True)
    created_by_name = Column(String(255), nullable=True)
    last_edited_by_type = Column(String(20), nullable=True)
    last_edited_by_id = Column(Integer, nullable=True)
    last_edited_by_name = Column(String(255), nullable=True)
    last_edited_at = Column(DateTime(timezone=True), nullable=True)
    attached_file_ids = Column(JSON, default=list)  # list of StoredFile IDs
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    assignees = relationship("TaskAssignee", back_populates="task", cascade="all, delete-orphan")
    comments = relationship("TaskComment", back_populates="task", cascade="all, delete-orphan")


class TaskAssignee(Base):
    __tablename__ = "task_assignees"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"))
    talent_id = Column(Integer, ForeignKey("talent.id"))
    role = Column(String(50), default="collaborator")
    added_at = Column(DateTime(timezone=True), server_default=func.now())
    task = relationship("Task", back_populates="assignees")


class TaskComment(Base):
    __tablename__ = "task_comments"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"))
    author_type = Column(String(20))
    author_id = Column(Integer)
    author_name = Column(String(255))
    content = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    task = relationship("Task", back_populates="comments")


# ═══════════════════════ TICKETS ═══════════════════════
class Ticket(Base):
    __tablename__ = "tickets"
    id = Column(Integer, primary_key=True, index=True)
    ref_code = Column(String(20), unique=True, nullable=True)
    title = Column(String(255), nullable=False)
    description = Column(Text)
    ticket_type = Column(String(20), default="external")
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True)
    talent_id = Column(Integer, ForeignKey("talent.id"), nullable=True)
    priority = Column(String(20), default="medium")
    status = Column(String(20), default="new")
    sla_response_minutes = Column(Integer, default=240)
    sla_resolution_minutes = Column(Integer, default=1440)
    first_response_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    sla_breached = Column(Boolean, default=False)
    # SOP attachment
    sop_id = Column(Integer, ForeignKey("sops.id"), nullable=True)
    ticket_sop = Column(Text, nullable=True)
    # Ownership tracking
    created_by_type = Column(String(20), nullable=True)
    created_by_id = Column(Integer, nullable=True)
    created_by_name = Column(String(255), nullable=True)
    last_edited_by_type = Column(String(20), nullable=True)
    last_edited_by_id = Column(Integer, nullable=True)
    last_edited_by_name = Column(String(255), nullable=True)
    last_edited_at = Column(DateTime(timezone=True), nullable=True)
    attached_file_ids = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    replies = relationship("TicketReply", back_populates="ticket", cascade="all, delete-orphan")


class TicketReply(Base):
    __tablename__ = "ticket_replies"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("tickets.id"))
    author_type = Column(String(20))
    author_name = Column(String(255))
    message = Column(Text)
    is_internal = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    ticket = relationship("Ticket", back_populates="replies")


# ═══════════════════════ MESSAGING ═══════════════════════
class MessageThread(Base):
    __tablename__ = "message_threads"
    id = Column(Integer, primary_key=True)
    thread_type = Column(String(20), default="dm")
    title = Column(String(255), nullable=True)
    clearance = Column(String(20), default="standard")  # standard, confidential, restricted
    pinned = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    participants = relationship("ThreadParticipant", back_populates="thread", cascade="all, delete-orphan")
    messages = relationship("Message", back_populates="thread", cascade="all, delete-orphan")


class ThreadParticipant(Base):
    __tablename__ = "thread_participants"
    id = Column(Integer, primary_key=True)
    thread_id = Column(Integer, ForeignKey("message_threads.id", ondelete="CASCADE"))
    user_type = Column(String(20))
    user_id = Column(Integer)
    user_name = Column(String(255))
    last_read_at = Column(DateTime(timezone=True), nullable=True)
    thread = relationship("MessageThread", back_populates="participants")


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True)
    thread_id = Column(Integer, ForeignKey("message_threads.id", ondelete="CASCADE"))
    sender_type = Column(String(20))
    sender_id = Column(Integer)
    sender_name = Column(String(255))
    content = Column(Text, nullable=False)
    attached_file_id = Column(Integer, ForeignKey("stored_files.id", ondelete="SET NULL"), nullable=True)
    pinned = Column(Boolean, default=False)
    deleted = Column(Boolean, default=False)
    edited = Column(Boolean, default=False)
    edited_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    thread = relationship("MessageThread", back_populates="messages")


class TeamMessage(Base):
    __tablename__ = "team_messages"
    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"))
    sender_type = Column(String(20))
    sender_id = Column(Integer)
    sender_name = Column(String(255))
    content = Column(Text, nullable=False)
    pinned = Column(Boolean, default=False)
    deleted = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ COMMUNITY BOARD ═══════════════════════
class CommunityPost(Base):
    __tablename__ = "community_posts"
    id = Column(Integer, primary_key=True)
    channel = Column(String(50), default="general")  # general, announcements, watercooler
    author_type = Column(String(20))
    author_id = Column(Integer)
    author_name = Column(String(255))
    content = Column(Text, nullable=False)
    pinned = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    comments = relationship("CommunityComment", back_populates="post", cascade="all, delete-orphan")


class CommunityComment(Base):
    __tablename__ = "community_comments"
    id = Column(Integer, primary_key=True)
    post_id = Column(Integer, ForeignKey("community_posts.id", ondelete="CASCADE"))
    author_type = Column(String(20))
    author_id = Column(Integer)
    author_name = Column(String(255))
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    post = relationship("CommunityPost", back_populates="comments")


class GroupChat(Base):
    """Admin-created group chats for collaboration"""
    __tablename__ = "group_chats"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    created_by = Column(String(20), default="admin")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    members = relationship("GroupChatMember", back_populates="group", cascade="all, delete-orphan")
    messages = relationship("GroupChatMessage", back_populates="group", cascade="all, delete-orphan")


class GroupChatMember(Base):
    __tablename__ = "group_chat_members"
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("group_chats.id", ondelete="CASCADE"))
    user_type = Column(String(20))  # talent, staff, admin
    user_id = Column(Integer)
    user_name = Column(String(255))
    group = relationship("GroupChat", back_populates="members")


class GroupChatMessage(Base):
    __tablename__ = "group_chat_messages"
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("group_chats.id", ondelete="CASCADE"))
    sender_type = Column(String(20))
    sender_id = Column(Integer)
    sender_name = Column(String(255))
    content = Column(Text, nullable=False)
    attached_file_id = Column(Integer, ForeignKey("stored_files.id", ondelete="SET NULL"), nullable=True)
    ai_flagged = Column(Boolean, default=False)
    ai_flag_reason = Column(Text, nullable=True)
    deleted = Column(Boolean, default=False)
    edited = Column(Boolean, default=False)
    edited_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    group = relationship("GroupChat", back_populates="messages")
class PortalUpdate(Base):
    """Admin-sent updates visible to client/talent/staff portals"""
    __tablename__ = "portal_updates"
    id = Column(Integer, primary_key=True)
    target_type = Column(String(20))  # all, client, talent, staff
    target_id = Column(Integer, nullable=True)  # specific entity or null for broadcast
    title = Column(String(255))
    content = Column(Text)
    priority = Column(String(20), default="normal")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ SOPs (Library) ═══════════════════════
class SOP(Base):
    __tablename__ = "sops"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    category = Column(String(100))
    tags = Column(JSON, default=list)
    content = Column(Text)
    version = Column(Integer, default=1)
    usage_count = Column(Integer, default=0)
    visible_to = Column(JSON, default=list)  # ["talent", "staff"] or ["all"]
    attachments = Column(JSON, default=list)  # [{name, url}]
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


# ═══════════════════════ FILE STORAGE ═══════════════════════
class StoredFile(Base):
    __tablename__ = "stored_files"
    id = Column(Integer, primary_key=True)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(50))  # mime-ish: pdf, image/png, docx, xlsx, video/mp4, etc.
    file_size_bytes = Column(Integer, default=0)
    # Storage: either file_data (legacy base64) or storage_path (disk)
    file_data = Column(Text)  # legacy base64 - kept for backward compat
    storage_path = Column(String(500), nullable=True)  # new: path relative to /app/data/files/
    # Metadata
    title = Column(String(255), nullable=True)  # friendly title
    description = Column(Text, nullable=True)
    tags = Column(JSON, default=list)  # list of strings for search
    # Ownership
    uploaded_by_type = Column(String(20))
    uploaded_by_id = Column(Integer)
    uploaded_by_name = Column(String(255))
    # Entity attachment (single)
    entity_type = Column(String(50), nullable=True)  # sop, task, ticket, message, library
    entity_id = Column(Integer, nullable=True)
    # Library visibility controls
    is_library = Column(Boolean, default=False)
    visible_to_talent_ids = Column(JSON, default=list)
    visible_to_staff_ids = Column(JSON, default=list)
    visible_to_client_ids = Column(JSON, default=list)
    visible_to_all_talent = Column(Boolean, default=False)
    visible_to_all_staff = Column(Boolean, default=False)
    # Versioning
    parent_file_id = Column(Integer, nullable=True)  # points to previous version
    version = Column(Integer, default=1)
    # Audit
    download_count = Column(Integer, default=0)
    last_accessed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class FileAccessLog(Base):
    """Audit trail of who downloaded/previewed what"""
    __tablename__ = "file_access_log"
    id = Column(Integer, primary_key=True)
    file_id = Column(Integer, ForeignKey("stored_files.id", ondelete="CASCADE"))
    accessor_type = Column(String(20))  # admin, talent, staff, client
    accessor_id = Column(Integer)
    accessor_name = Column(String(255))
    action = Column(String(20))  # view, download
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ FINANCE ═══════════════════════
class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True, index=True)
    ref_code = Column(String(20), unique=True, nullable=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True)
    amount = Column(Float, default=0.0)
    currency = Column(String(3), default="GBP")
    status = Column(String(20), default="draft")
    due_date = Column(DateTime, nullable=True)
    paid_at = Column(DateTime, nullable=True)
    description = Column(String(500))
    line_items = Column(JSON, default=list)
    attached_file_ids = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class Expense(Base):
    __tablename__ = "expenses"
    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(100))
    description = Column(String(500))
    amount = Column(Float, default=0.0)
    currency = Column(String(3), default="GBP")
    recurring = Column(Boolean, default=False)
    talent_id = Column(Integer, ForeignKey("talent.id"), nullable=True)
    date = Column(DateTime, nullable=True)
    attached_file_ids = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


# ═══════════════════════ LEADS ═══════════════════════
class Lead(Base):
    __tablename__ = "leads"
    id = Column(Integer, primary_key=True)
    company_name = Column(String(255))
    website = Column(String(255))
    industry = Column(String(100))
    company_size = Column(String(50))
    contact_name = Column(String(255))
    contact_email = Column(String(255))
    contact_phone = Column(String(50))
    contact_title = Column(String(100))
    source = Column(String(50), default="manual")
    status = Column(String(50), default="new")
    score = Column(Float, default=0.0)
    estimated_mrr = Column(Float, default=0.0)
    ai_analysis = Column(Text, nullable=True)
    notes = Column(Text)
    next_action = Column(String(255), nullable=True)
    next_action_date = Column(DateTime, nullable=True)
    location_region = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


# ═══════════════════════ AI SYSTEM ═══════════════════════
class AIDecision(Base):
    __tablename__ = "ai_decisions"
    id = Column(Integer, primary_key=True)
    executive = Column(String(50))
    action = Column(String(255))
    entity_type = Column(String(50))
    entity_id = Column(Integer, nullable=True)
    decision_data = Column(JSON)
    rationale = Column(Text)
    status = Column(String(20), default="pending")  # pending, executed, rejected
    impact_score = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AutopilotLog(Base):
    __tablename__ = "autopilot_logs"
    id = Column(Integer, primary_key=True)
    action_type = Column(String(100))
    description = Column(Text)
    executive = Column(String(50))
    result = Column(Text)
    revenue_impact = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AIActivity(Base):
    __tablename__ = "ai_activity"
    id = Column(Integer, primary_key=True)
    executive = Column(String(10))
    action_type = Column(String(50))
    summary = Column(String(500))
    detail = Column(Text, nullable=True)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(Integer, nullable=True)
    confidence = Column(Float, default=0.9)
    executed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AIConversation(Base):
    __tablename__ = "ai_conversations"
    id = Column(Integer, primary_key=True)
    executive = Column(String(10))
    messages = Column(JSON, default=list)
    title = Column(String(255), nullable=True)
    saved = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class AIBriefing(Base):
    """Stored AI briefings — generated every cycle"""
    __tablename__ = "ai_briefings"
    id = Column(Integer, primary_key=True)
    briefing_type = Column(String(50), default="daily")
    content = Column(Text)
    alerts = Column(JSON, default=list)
    opportunities = Column(JSON, default=list)
    risks = Column(JSON, default=list)
    world_intel = Column(JSON, default=list)  # external market/economic data
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Simulation(Base):
    __tablename__ = "simulations"
    id = Column(Integer, primary_key=True)
    name = Column(String(255))
    scenario = Column(String(50))
    months_ahead = Column(Integer, default=12)
    input_data = Column(JSON)
    projections = Column(JSON)
    ai_narrative = Column(Text)
    variables = Column(JSON, default=dict)  # custom toggle variables
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ SYSTEM ═══════════════════════
class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    actor = Column(String(100))
    action = Column(String(100), nullable=False)
    entity_type = Column(String(50))
    entity_id = Column(Integer)
    details = Column(JSON)
    ip_address = Column(String(45))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    target_type = Column(String(20))
    target_id = Column(Integer)
    title = Column(String(255))
    message = Column(Text)
    severity = Column(String(20), default="info")
    category = Column(String(50), default="general")
    read = Column(Boolean, default=False)
    action_url = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ ORG ═══════════════════════
class Department(Base):
    __tablename__ = "departments"
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    head_talent_id = Column(Integer, ForeignKey("talent.id"), nullable=True)
    color = Column(String(7), default="#0a84ff")
    icon = Column(String(10), default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Team(Base):
    __tablename__ = "teams"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    description = Column(Text, nullable=True)
    # Visual
    color = Column(String(20), default="#3b9eff")
    icon = Column(String(10), default="👥")
    # Status
    status = Column(String(20), default="active")  # active, on_hold, archived
    tags = Column(JSON, default=list)
    # Integrations
    slack_channel = Column(String(255), nullable=True)
    # Meetings
    meeting_cadence = Column(String(20), default="none")  # daily, weekly, biweekly, monthly, none
    meeting_day = Column(String(20), nullable=True)  # monday-sunday
    meeting_time = Column(String(10), nullable=True)  # HH:MM
    # Goals & KPIs
    goals = Column(Text, nullable=True)
    kpis = Column(JSON, default=list)  # [{name, target, current}]
    # SOPs
    sop_ids = Column(JSON, default=list)
    # Capacity & billing
    capacity_hours = Column(Integer, default=0)
    hourly_rate = Column(Float, default=0.0)
    # Admin notes
    notes = Column(Text, nullable=True)
    archived_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TeamMember(Base):
    __tablename__ = "team_members"
    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"))
    talent_id = Column(Integer, ForeignKey("talent.id"))
    role_in_team = Column(String(100), default="Member")
    is_lead = Column(Boolean, default=False)
    joined_at = Column(DateTime(timezone=True), server_default=func.now())


class InternalStaff(Base):
    __tablename__ = "internal_staff"
    id = Column(Integer, primary_key=True)
    login_id = Column(String(50), unique=True, nullable=True, index=True)
    portal_password_hash = Column(String(255), nullable=True)
    portal_enabled = Column(Boolean, default=False)
    full_name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True)
    role = Column(String(100))
    department = Column(String(100))
    phone = Column(String(50), nullable=True)
    location_region = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)
    location_city = Column(String(100), nullable=True)
    timezone = Column(String(100), nullable=True)
    start_date = Column(DateTime, nullable=True)
    salary = Column(Float, default=0.0)
    hourly_rate = Column(Float, default=0.0)
    weekly_capacity_hours = Column(Integer, default=40)
    skills = Column(JSON, default=list)
    languages = Column(JSON, default=list)
    bio = Column(Text, nullable=True)
    overall_score = Column(Float, default=80.0)
    burnout_risk = Column(String(10), default="low")
    churn_risk = Column(String(10), default="low")
    trend_30d = Column(Float, default=0.0)
    internet_mbps = Column(Integer, nullable=True)
    status = Column(String(20), default="active")
    presence = Column(String(20), default="offline")
    last_seen_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ WORKFLOW BOARD ═══════════════════════
class WorkflowEntry(Base):
    __tablename__ = "workflow_entries"
    id = Column(Integer, primary_key=True)
    entry_type = Column(String(50), default="idea")  # idea, strategy, wargame, note, decision
    title = Column(String(255))
    content = Column(Text)
    tags = Column(JSON, default=list)
    status = Column(String(50), default="draft")  # draft, active, archived
    priority = Column(String(20), default="medium")
    pinned = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class UndoLog(Base):
    __tablename__ = "undo_log"
    id = Column(Integer, primary_key=True)
    entity_type = Column(String(50))
    entity_data = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ ACTIVITY LOG ═══════════════════════
class ActivityLog(Base):
    """Chronological log of everything that happens in the system"""
    __tablename__ = "activity_log"
    id = Column(Integer, primary_key=True)
    actor_type = Column(String(20))  # admin, talent, staff, system, ai
    actor_name = Column(String(255))
    action = Column(String(100))
    entity_type = Column(String(50))
    entity_id = Column(Integer, nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ═══════════════════════ AUTOMATION / AI ACTIONS ═══════════════════════
class AutomationRun(Base):
    """Every scheduler tick is logged here so admin can see what ran"""
    __tablename__ = "automation_runs"
    id = Column(Integer, primary_key=True)
    job_name = Column(String(100), nullable=False)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(20), default="running")  # running, ok, error
    items_checked = Column(Integer, default=0)
    items_flagged = Column(Integer, default=0)
    error = Column(Text, nullable=True)


class AutomationRule(Base):
    """Configurable rules the scheduler applies. Admin can enable/disable/tune."""
    __tablename__ = "automation_rules"
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    trigger_type = Column(String(50))  # overdue_task, sla_breach, capacity, at_risk_client, auto_assign
    config = Column(JSON, default=dict)  # thresholds, cooldowns, weights
    is_enabled = Column(Boolean, default=True)
    require_approval = Column(Boolean, default=True)
    notify_admin = Column(Boolean, default=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AIAction(Base):
    """Every action the automation wants to take (proposed, approved, executed, or rejected)"""
    __tablename__ = "ai_actions"
    id = Column(Integer, primary_key=True)
    action_type = Column(String(50), nullable=False)  # assign_task, reassign_task, notify, flag_at_risk
    target_type = Column(String(50))  # task, ticket, talent, client
    target_id = Column(Integer)
    payload = Column(JSON, default=dict)  # params of the action (e.g. {"talent_id": 5})
    reason = Column(Text)  # human-readable why
    source_rule = Column(String(100), nullable=True)  # which rule proposed this
    status = Column(String(20), default="proposed")  # proposed, approved, executed, auto_executed, rejected, failed
    proposed_at = Column(DateTime(timezone=True), server_default=func.now())
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(String(255), nullable=True)
    executed_at = Column(DateTime(timezone=True), nullable=True)
    result = Column(Text, nullable=True)


class AutomationCooldown(Base):
    """Prevents spamming alerts for the same entity — tracks when we last flagged something"""
    __tablename__ = "automation_cooldowns"
    id = Column(Integer, primary_key=True)
    rule_name = Column(String(100), nullable=False)
    entity_type = Column(String(50))
    entity_id = Column(Integer)
    last_triggered = Column(DateTime(timezone=True), server_default=func.now())


class SystemMetrics(Base):
    """Singleton row holding cached org-wide metrics (revenue forecast etc.)"""
    __tablename__ = "system_metrics"
    id = Column(Integer, primary_key=True, default=1)
    current_mrr = Column(Float, default=0.0)
    at_risk_mrr = Column(Float, default=0.0)
    forecast_30d = Column(Float, default=0.0)
    growth_capacity_gbp = Column(Float, default=0.0)  # unused capacity × rate × 4 weeks
    total_clients = Column(Integer, default=0)
    at_risk_clients = Column(Integer, default=0)
    critical_clients = Column(Integer, default=0)
    total_talent = Column(Integer, default=0)
    burnout_talent = Column(Integer, default=0)
    total_staff = Column(Integer, default=0)
    burnout_staff = Column(Integer, default=0)
    avg_talent_score = Column(Float, default=0.0)
    avg_client_health = Column(Float, default=0.0)
    updated_at = Column(DateTime(timezone=True), nullable=True)


class SystemSettings(Base):
    """Singleton row for admin-configurable system settings (Telegram prefs, etc.)"""
    __tablename__ = "system_settings"
    id = Column(Integer, primary_key=True, default=1)
    telegram_enabled = Column(Boolean, default=True)
    telegram_categories = Column(JSON, default=lambda: {
        "sla_breach": True,
        "churn": True,
        "burnout": True,
        "new_ticket": True,
        "overdue_task": False,
        "at_risk_client": False,
        "over_capacity": False,
        "ceo_scan": False,
    })
    automation_execution_enabled = Column(Boolean, default=True)  # kill switch
    updated_at = Column(DateTime(timezone=True), nullable=True)
