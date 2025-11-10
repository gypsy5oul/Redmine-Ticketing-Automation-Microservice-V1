#!/usr/bin/env python3
"""
Ticket Service - Microservice for ticket management and processing

Port: 8002
Dependencies: Shared PostgreSQL database, Redis

Endpoints:
- GET /api/v1/tickets - List tickets with filters
- GET /api/v1/tickets/{id} - Get single ticket
- POST /api/v1/tickets/process - Process new ticket from Redmine
- PUT /api/v1/tickets/{id} - Update ticket
- POST /api/v1/tickets/{id}/resolve - Resolve ticket
- GET /api/v1/tickets/{id}/comments - Get ticket comments
- POST /api/v1/tickets/{id}/comments - Add comment
- PUT /api/v1/comments/{id} - Update comment
- DELETE /api/v1/comments/{id} - Delete comment
"""

import os
import sys
import enum
import json
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

# FastAPI
from fastapi import FastAPI, Depends, HTTPException, status, Query, Request, Header, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

# Add shared module to path
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
SHARED_PATH = os.path.abspath(os.path.join(CURRENT_DIR, "..", "..", "shared"))
if SHARED_PATH not in sys.path:
    sys.path.append(SHARED_PATH)

# Import smart routing module
from smart_routing import smart_route_ticket, rule_based_routing

# Import shared auth and logging utilities
from shared.auth_utils import (
    setup_logging,
    log_request,
    log_error,
    get_current_user,
    require_admin,
    User
)

# Database
from sqlalchemy import (
    create_engine, Column, Integer, String, Boolean, DateTime,
    ForeignKey, Float, Text, Enum, and_, or_, desc, func
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, sessionmaker, relationship

# Security
from jose import JWTError, jwt
from passlib.context import CryptContext

# Redis
import redis

# Shared models
from shared.models.ticket import (
    TicketHistory,
    TicketStatus,
    TicketPriority,
    TicketCategory,
    ComplexityLevel,
    TicketComment,
    TicketCollaboration,
    CommentType,
)
from shared.models.team import TeamMember, TeamLevel
from shared.models.sla import SLATracker, SLAStatus
from shared.models.filter import SavedTicketFilter
from shared.models.work_session import WorkSession, SessionType, EngineerWorkStatus

# Logging
from loguru import logger

# HTTP client for external services
import requests

# ============================================================================
# SETTINGS & CONFIGURATION
# ============================================================================

class Settings(BaseSettings):
    """Service configuration"""
    # Database
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql://devops_user:devops_password_change_this@postgres:5432/devops_tickets"
    )

    # Redis
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))

    # JWT Authentication
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "your-secret-key")
    JWT_ALGORITHM: str = "HS256"

    # Redmine Integration
    REDMINE_BASE_URL: str = os.getenv("REDMINE_BASE_URL", "https://redmine.example.com")
    REDMINE_API_KEY: str = os.getenv("REDMINE_API_KEY", "")

    # LLM Service (optional)
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "http://localhost:11434")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "llama2")
    LLM_ENABLED: bool = os.getenv("LLM_ENABLED", "false").lower() == "true"

    # Service
    SERVICE_NAME: str = "ticket-service"
    SERVICE_PORT: int = 8002

    class Config:
        env_file = ".env"

settings = Settings()

# ============================================================================
# DATABASE SETUP
# ============================================================================

Base = declarative_base()

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    """Database dependency"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Redis
try:
    redis_client = redis.Redis(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        db=settings.REDIS_DB,
        decode_responses=True,
        socket_connect_timeout=5
    )
    redis_client.ping()
    logger.info(f"✅ Connected to Redis at {settings.REDIS_HOST}:{settings.REDIS_PORT}")
except Exception as e:
    logger.warning(f"⚠️ Redis connection failed: {e}")
redis_client = None

def get_redis():
    return redis_client


def _enum_value(value):
    """Return enum's value when available."""
    return value.value if hasattr(value, "value") else value


def build_work_summary(db: Session, ticket_id: int) -> Optional[Dict[str, Any]]:
    """Aggregate work-session details for a ticket."""
    ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()

    if not ticket:
        return None

    sessions = (
        db.query(WorkSession)
        .filter(WorkSession.ticket_id == ticket_id)
        .order_by(WorkSession.started_at.asc())
        .all()
    )

    now = datetime.now(timezone.utc)
    session_payloads: List[Dict[str, Any]] = []
    active_session_payload: Optional[Dict[str, Any]] = None

    for session in sessions:
        duration = session.duration_minutes or 0
        if session.is_active and session.started_at:
            duration = int((now - session.started_at).total_seconds() / 60)

        payload = {
            "id": session.id,
            "type": _enum_value(session.session_type),
            "team_member_id": session.team_member_id,
            "started_at": session.started_at.isoformat() if session.started_at else None,
            "ended_at": session.ended_at.isoformat() if session.ended_at else None,
            "duration_minutes": duration,
            "is_active": session.is_active,
            "notes": session.notes,
            "paused_reason": session.paused_reason,
        }
        session_payloads.append(payload)

        if session.is_active:
            active_session_payload = payload

    return {
        "ticket_id": ticket.id,
        "redmine_ticket_id": ticket.redmine_ticket_id,
        "work_started_at": ticket.work_started_at.isoformat() if getattr(ticket, "work_started_at", None) else None,
        "total_work_minutes": ticket.total_work_minutes or 0,
        "total_waiting_minutes": ticket.total_waiting_minutes or 0,
        "total_idle_minutes": getattr(ticket, "total_idle_minutes", 0) or 0,
        "work_efficiency_percent": ticket.work_efficiency_percent,
        "work_sessions": session_payloads,
        "active_session": active_session_payload,
    }


def hydrate_ticket_issues(db: Session, tickets: List[TicketHistory]) -> Dict[int, List[Dict[str, Any]]]:
    """
    Fetch attachments (and requester names when missing) from Redmine for each ticket.
    Returns mapping of redmine_ticket_id -> attachments list.
    """
    if not tickets:
        return {}

    redmine_service = RedmineService()
    attachments_by_ticket: Dict[int, List[Dict[str, Any]]] = {}
    updated = False

    for ticket in tickets:
        issue = redmine_service.get_issue(ticket.redmine_ticket_id)
        if not issue:
            attachments_by_ticket[ticket.redmine_ticket_id] = []
            continue

        attachments_by_ticket[ticket.redmine_ticket_id] = issue.get("attachments", [])

        if not ticket.requester_name:
            author = issue.get("author") or {}
            author_name = author.get("name")
            if author_name:
                ticket.requester_name = author_name
                updated = True

    if updated:
        try:
            db.flush()
            db.commit()
        except Exception as commit_error:
            db.rollback()
            logger.warning(f"⚠️ Failed to persist requester names: {commit_error}")

    return attachments_by_ticket


class TicketWebSocketManager:
    """Manage ticket-specific websocket connections."""

    def __init__(self):
        self.connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, ticket_id: str):
        await websocket.accept()
        self.connections.setdefault(ticket_id, []).append(websocket)

    def disconnect(self, websocket: WebSocket, ticket_id: str):
        if ticket_id in self.connections:
            self.connections[ticket_id] = [
                ws for ws in self.connections[ticket_id] if ws != websocket
            ]
            if not self.connections[ticket_id]:
                self.connections.pop(ticket_id, None)

    async def broadcast(self, ticket_id: str, message: Dict[str, Any]):
        connections = self.connections.get(ticket_id, [])
        for ws in list(connections):
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(ws, ticket_id)


ws_manager = TicketWebSocketManager()

# ============================================================================
# MODELS
# ============================================================================

# --- User Role ---
class UserRole(str, enum.Enum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    MANAGER = "manager"
    VIEWER = "viewer"

# --- User Model ---
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, nullable=False)
    email = Column(String(200), unique=True, nullable=False)
    hashed_password = Column(String(200), nullable=False)
    role = Column(Enum(UserRole, name='user_role'), default=UserRole.VIEWER)
    active = Column(Boolean, default=True)

# ============================================================================
# SECURITY
# ============================================================================

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def decode_token(token: str) -> Dict[str, Any]:
    """Decode JWT token"""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM]
        )
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials"
        )

async def get_current_user(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> User:
    """Get current user from Authorization header"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"})

    token = authorization.split(" ", 1)[1].strip()
    payload = decode_token(token)
    user_id = payload.get("sub")

    user = db.query(User).filter(User.id == int(user_id)).first() if user_id is not None else None
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="User not found")

    return user


async def get_current_user_optional(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """
    Best-effort current user lookup.
    Returns None instead of raising if no/invalid token.
    """
    if not authorization or not authorization.startswith("Bearer "):
        return None

    token = authorization.split(" ", 1)[1].strip()

    try:
        payload = decode_token(token)
    except HTTPException:
        return None

    user_id = payload.get("sub")
    if user_id is None:
        return None

    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user or not user.active:
        return None

    return user

# ============================================================================
# SERVICES
# ============================================================================

class RedmineService:
    """Simplified Redmine integration"""

    def __init__(self):
        self.base_url = settings.REDMINE_BASE_URL
        self.api_key = settings.REDMINE_API_KEY
        self.headers = {
            'X-Redmine-API-Key': self.api_key,
            'Content-Type': 'application/json'
        }

    def update_issue(self, issue_id: int, assigned_to_id: int = None,
                     status_id: int = None, notes: str = None) -> bool:
        """Update Redmine issue"""
        try:
            url = f"{self.base_url}/issues/{issue_id}.json"
            payload = {"issue": {}}

            if assigned_to_id:
                payload["issue"]["assigned_to_id"] = assigned_to_id
            if status_id:
                payload["issue"]["status_id"] = status_id
            if notes:
                payload["issue"]["notes"] = notes

            response = requests.put(url, headers=self.headers, json=payload, timeout=10)
            response.raise_for_status()

            logger.info(f"✅ Updated Redmine issue {issue_id}")
            return True

        except Exception as e:
            logger.error(f"❌ Failed to update Redmine issue: {e}")
            return False

    def get_issue(self, issue_id: int) -> Optional[Dict[str, Any]]:
        """Fetch issue details (including attachments) from Redmine."""
        try:
            url = f"{self.base_url}/issues/{issue_id}.json?include=attachments,custom_fields"
            response = requests.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
            data = response.json()
            return data.get("issue")
        except Exception as e:
            logger.error(f"❌ Failed to fetch Redmine issue {issue_id}: {e}")
            return None

class EnhancedLLMService:
    """Enhanced 3-stage LLM analysis service with caching"""

    def __init__(self):
        self.enabled = settings.LLM_ENABLED
        self.base_url = settings.LLM_BASE_URL
        self.model = settings.LLM_MODEL
        self.redis = get_redis()
        self.cache_ttl = 604800  # 7 days

    def analyze_ticket(self, ticket: Dict) -> Dict:
        """
        Multi-stage ticket analysis with Redis caching

        Returns:
            {
                "classification": {...},
                "action_plan": str,
                "initial_response": str,
                "estimated_effort": float,
                "complexity": str,
                "cached": bool
            }
        """
        if not self.enabled:
            return self._fallback_analysis(ticket)

        # Check cache
        cache_key = self._generate_cache_key(ticket, "full")
        if self.redis:
            cached = self.redis.get(cache_key)
            if cached:
                logger.info(f"🚀 Using cached LLM analysis for ticket #{ticket.get('id')}")
                result = json.loads(cached)
                result["cached"] = True
                return result

        # Cache miss - perform full 3-stage analysis
        try:
            logger.info(f"🤖 Performing fresh 3-stage LLM analysis for ticket #{ticket.get('id')}")

            # Stage 1: Classification
            classification = self._classify_ticket(ticket)

            # Stage 2: Generate action plan
            action_plan = self._generate_action_plan(ticket, classification)

            # Stage 3: Create customer-facing response
            initial_response = self._generate_initial_response(ticket, classification, action_plan)

            result = {
                "classification": classification,
                "action_plan": action_plan,
                "initial_response": initial_response,
                "estimated_effort": classification.get("estimated_hours", 4),
                "complexity": classification.get("complexity", "moderate"),
                "cached": False
            }

            # Cache the complete result
            if self.redis:
                self.redis.setex(cache_key, self.cache_ttl, json.dumps(result))

            logger.info(f"✅ 3-stage LLM analysis completed for ticket #{ticket.get('id')}")
            return result

        except Exception as e:
            logger.error(f"❌ LLM analysis failed: {e}")
            return self._fallback_analysis(ticket)

    def _generate_cache_key(self, ticket: Dict, stage: str = "full") -> str:
        """Generate cache key from ticket content"""
        content = f"{ticket.get('subject', '')}|{ticket.get('description', '')}|{ticket.get('priority', '')}"
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        return f"llm:cache:{stage}:{content_hash}"

    def _classify_ticket(self, ticket: Dict) -> Dict:
        """Stage 1: Classify ticket (category, complexity, skills)"""
        prompt = f"""Analyze this DevOps support ticket and classify it.

Ticket: {ticket.get('subject', '')}
Description: {ticket.get('description', '')}
Priority: {ticket.get('priority', 'P3')}
Environment: {ticket.get('environment', 'unknown')}

Provide a JSON response with:
{{
    "category": "one of: kubernetes, database, network, cicd, messaging, storage, application, security, other",
    "complexity": "one of: simple, moderate, complex, critical",
    "estimated_hours": number,
    "required_skills": ["skill1", "skill2"],
    "confidence": 0.0-1.0
}}

Respond ONLY with valid JSON."""

        try:
            response = self._call_llm(prompt, temperature=0.3)
            return json.loads(response)
        except:
            return self._rule_based_classification(ticket)

    def _generate_action_plan(self, ticket: Dict, classification: Dict) -> str:
        """Stage 2: Generate detailed action plan for engineer"""
        category = classification.get('category', 'other')
        complexity = classification.get('complexity', 'moderate')

        prompt = f"""You are a senior DevOps engineer. Create a detailed action plan for this ticket.

Ticket: #{ticket.get('id')}
Subject: {ticket.get('subject')}
Category: {category}
Complexity: {complexity}
Environment: {ticket.get('environment', 'unknown')}

Generate a professional action plan with:

## 🎯 Immediate Actions (0-15 minutes)
- First 3-5 immediate diagnostic steps

## 🔍 Investigation Steps
- Detailed troubleshooting steps with actual commands
- Expected outputs and what to look for
- Common gotchas

## 📊 Data Collection
- What logs/metrics to gather
- Diagnostic commands to run

## 🛠️ Resolution Approach
- Step-by-step resolution plan
- Alternative approaches if needed

## ⏱️ Time Estimate
- Estimated time with breakdown

Use category-appropriate commands (e.g. kubectl/helm for Kubernetes, gitlab/jenkins for CI/CD, psql/mysql for databases).
Format in clear markdown."""

        return self._call_llm(prompt, temperature=0.7)

    def _generate_initial_response(self, ticket: Dict, classification: Dict, action_plan: str) -> str:
        """Stage 3: Generate customer-facing initial response"""
        prompt = f"""Generate a professional customer-facing initial response for this DevOps ticket.

Ticket: #{ticket.get('id')}
Subject: {ticket.get('subject')}
Category: {classification.get('category')}
Priority: {ticket.get('priority', 'P3')}
Requester: {ticket.get('requester_name', 'Valued Customer')}

Create a professional support response with:

1. Begin with 'Dear [REQUESTER_NAME],'
2. Concise acknowledgment of the request
3. Initial assessment using information from the ticket
4. Any additional information needed (if relevant):
   - Business Impact
   - Error Details
   - Timeline Expectations
5. Next steps or timeline
6. Professional closing with your signature

Tone: Professional, empathetic, confident (like Red Hat or AWS support).
Format in clear paragraphs."""

        return self._call_llm(prompt, temperature=0.7)

    def _call_llm(self, prompt: str, temperature: float = 0.5) -> str:
        """Call LLM API"""
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "temperature": temperature,
                    "stream": False
                },
                timeout=60
            )
            response.raise_for_status()

            # Parse Ollama response
            data = response.json()
            return data.get("response", "")

        except Exception as e:
            logger.error(f"❌ LLM API call failed: {e}")
            raise

    def _rule_based_classification(self, ticket: Dict) -> Dict:
        """Fallback rule-based classification"""
        subject_lower = ticket.get('subject', '').lower()
        description_lower = ticket.get('description', '').lower()
        combined = subject_lower + " " + description_lower

        # Simple keyword-based classification
        if any(kw in combined for kw in ['k8s', 'kubernetes', 'pod', 'deployment', 'helm']):
            category = 'kubernetes'
        elif any(kw in combined for kw in ['database', 'postgres', 'mysql', 'sql', 'db']):
            category = 'database'
        elif any(kw in combined for kw in ['gitlab', 'jenkins', 'ci/cd', 'pipeline', 'build']):
            category = 'cicd'
        elif any(kw in combined for kw in ['network', 'firewall', 'dns', 'connection']):
            category = 'network'
        else:
            category = 'other'

        # Simple complexity estimation
        priority = ticket.get('priority', 'P3')
        if priority in ['P1', 'P2']:
            complexity = 'complex'
            estimated_hours = 6
        else:
            complexity = 'moderate'
            estimated_hours = 4

        return {
            "category": category,
            "complexity": complexity,
            "estimated_hours": estimated_hours,
            "required_skills": [category],
            "confidence": 0.5,
            "prediction_method": "rule_based"
        }

    def _fallback_analysis(self, ticket: Dict) -> Dict:
        """Fallback when LLM is disabled or fails"""
        classification = self._rule_based_classification(ticket)

        return {
            "classification": classification,
            "action_plan": "1. Review ticket details\n2. Investigate the issue\n3. Provide resolution",
            "initial_response": f"Dear Customer,\n\nWe have received your support ticket and are investigating the issue. We will update you shortly.\n\nBest regards,\nSupport Team",
            "estimated_effort": classification["estimated_hours"],
            "complexity": classification["complexity"],
            "cached": False
        }


# ============================================================================
# Pydantic Schemas
# ============================================================================

class WorkPauseRequest(BaseModel):
    """Pause work request payload"""
    reason: str = Field(..., description="waiting_customer, waiting_approval, waiting_deployment, waiting_external")
    notes: Optional[str] = Field(None, max_length=500)

# ============================================================================
# FASTAPI APPLICATION
# ============================================================================

app = FastAPI(
    title="Ticket Service",
    description="Ticket management and processing microservice",
    version="1.0.0"
)

# Setup enhanced logging with request tracking
logger = setup_logging("ticket-service", os.getenv("LOG_LEVEL", "INFO"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================================================
# ENDPOINTS
# ============================================================================

@app.get("/health")
async def health_check():
    return {
        "service": settings.SERVICE_NAME,
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }

@app.get("/api/v1/tickets", tags=["Tickets"])
async def get_tickets(
    request: Request,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    team_level: Optional[str] = None,
    sla_status: Optional[str] = None,
    assigned_to_id: Optional[int] = None,
    created_from: Optional[str] = None,
    created_to: Optional[str] = None,
    ticket_number: Optional[str] = None,
    filter_id: Optional[int] = None,
    limit: int = Query(100, le=200),
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List tickets with advanced filtering - mirrors monolithic response structure.
    """
    log_request(logger, request, current_user.id, "GET /api/v1/tickets")
    try:
        query_params = request.query_params

        def normalize_priority(value: Optional[str]) -> Optional[TicketPriority]:
            if not value:
                return None
            normalized = value.strip()
            alias = {
                "P1": "P1(Critical)",
                "P1CRITICAL": "P1(Critical)",
                "P2": "P2(High)",
                "P2HIGH": "P2(High)",
                "P3": "P3(Medium)",
                "P4": "P4(Low)",
                "P5": "P5(Trivial)",
            }
            lookup_key = normalized.upper().replace(" ", "")
            resolved = alias.get(lookup_key, normalized)
            try:
                return TicketPriority(resolved)
            except ValueError:
                logger.debug(f"Unknown priority filter '{value}' ignored")
                return None

        def parse_datetime(raw: Optional[str]) -> Optional[datetime]:
            if not raw:
                return None
            try:
                if raw.endswith("Z"):
                    raw = raw.replace("Z", "+00:00")
                return datetime.fromisoformat(raw)
            except ValueError:
                logger.debug(f"Invalid datetime '{raw}' ignored")
                return None

        def extend_filter(bucket: Dict[str, List[Any]], key: str, values: List[Any]) -> None:
            existing = bucket.setdefault(key, [])
            for value in values:
                if value is None:
                    continue
                if value not in existing:
                    existing.append(value)

        filters_payload: Dict[str, Any] = {
            "statuses": [],
            "priorities": [],
            "team_levels": [],
            "sla_statuses": [],
            "assigned_to_ids": [],
            "categories": [],
            "created_from": None,
            "created_to": None,
            "ticket_number": None,
        }

        extend_filter(filters_payload, "statuses", [status] if status else [])
        extend_filter(filters_payload, "priorities", [priority] if priority else [])
        extend_filter(filters_payload, "team_levels", [team_level] if team_level else [])
        extend_filter(filters_payload, "sla_statuses", [sla_status] if sla_status else [])
        if assigned_to_id is not None:
            extend_filter(filters_payload, "assigned_to_ids", [assigned_to_id])
        if created_from:
            filters_payload["created_from"] = created_from
        if created_to:
            filters_payload["created_to"] = created_to
        if ticket_number:
            filters_payload["ticket_number"] = ticket_number

        extend_filter(filters_payload, "statuses", query_params.getlist("status"))
        extend_filter(filters_payload, "priorities", query_params.getlist("priority"))
        extend_filter(filters_payload, "team_levels", query_params.getlist("team_level"))
        extend_filter(filters_payload, "sla_statuses", query_params.getlist("sla_status"))
        extend_filter(
            filters_payload,
            "assigned_to_ids",
            [int(v) for v in query_params.getlist("assigned_to_id") if v.isdigit()],
        )
        extend_filter(filters_payload, "categories", query_params.getlist("category"))
        extend_filter(filters_payload, "categories", query_params.getlist("categories"))

        saved_filters_applied = None
        requested_filter_id = filter_id or (
            int(query_params.get("filter_id")) if query_params.get("filter_id") else None
        )
        if requested_filter_id:
            saved_filter = (
                db.query(SavedTicketFilter)
                .filter(SavedTicketFilter.id == requested_filter_id)
                .first()
            )
            if not saved_filter:
                raise HTTPException(status_code=404, detail="Saved filter not found")
            saved_filters_applied = {
                "id": saved_filter.id,
                "name": saved_filter.name,
                "description": saved_filter.description,
            }
            payload = saved_filter.filters or {}
            extend_filter(filters_payload, "statuses", payload.get("statuses", []))
            extend_filter(filters_payload, "priorities", payload.get("priorities", []))
            extend_filter(filters_payload, "team_levels", payload.get("team_levels", []))
            extend_filter(filters_payload, "sla_statuses", payload.get("sla_statuses", []))
            extend_filter(filters_payload, "categories", payload.get("categories", []))
            extend_filter(filters_payload, "assigned_to_ids", payload.get("assigned_to_ids", []))
            if payload.get("created_from"):
                filters_payload["created_from"] = payload.get("created_from")
            if payload.get("created_to"):
                filters_payload["created_to"] = payload.get("created_to")
            if payload.get("ticket_number"):
                filters_payload["ticket_number"] = payload.get("ticket_number")

        status_filters: List[TicketStatus] = []
        for status_val in filters_payload["statuses"]:
            try:
                status_filters.append(TicketStatus(status_val))
            except ValueError:
                logger.debug(f"Ignoring unknown status '{status_val}'")

        priority_filters: List[TicketPriority] = []
        for priority_val in filters_payload["priorities"]:
            normalized = normalize_priority(priority_val)
            if normalized:
                priority_filters.append(normalized)

        team_level_filters: List[str] = []
        for level in filters_payload["team_levels"]:
            if not level:
                continue
            normalized = str(level).upper()
            if normalized in {"L1", "L2", "L3"}:
                team_level_filters.append(normalized)

        category_filters: List[TicketCategory] = []
        for category_value in filters_payload["categories"]:
            if not category_value:
                continue
            normalized_category = category_value.lower()
            try:
                category_filters.append(TicketCategory(normalized_category))
            except ValueError:
                logger.debug(f"Ignoring unknown category '{category_value}'")

        assigned_to_filters: List[int] = []
        for raw_id in filters_payload["assigned_to_ids"]:
            try:
                assigned_to_filters.append(int(raw_id))
            except (TypeError, ValueError):
                logger.debug(f"Invalid assignee '{raw_id}' ignored")

        created_from_dt = parse_datetime(filters_payload.get("created_from"))
        created_to_dt = parse_datetime(filters_payload.get("created_to"))
        sla_filters = [value.lower() for value in filters_payload["sla_statuses"] if value]

        filters: List[Any] = []
        need_sla_join = False

        if status_filters:
            filters.append(TicketHistory.status.in_(status_filters))
        if priority_filters:
            filters.append(TicketHistory.priority.in_(priority_filters))
        if team_level_filters:
            filters.append(TicketHistory.team_level.in_(team_level_filters))
        if category_filters:
            filters.append(TicketHistory.category.in_(category_filters))
        if assigned_to_filters:
            filters.append(TicketHistory.assigned_to_id.in_(assigned_to_filters))
        if created_from_dt:
            filters.append(TicketHistory.created_at >= created_from_dt)
        if created_to_dt:
            filters.append(TicketHistory.created_at <= created_to_dt)

        ticket_number_value = filters_payload.get("ticket_number")
        if ticket_number_value:
            try:
                ticket_num = int(str(ticket_number_value).strip())
                filters.append(TicketHistory.redmine_ticket_id == ticket_num)
            except (TypeError, ValueError):
                logger.debug(f"Ignoring invalid ticket number '{ticket_number_value}'")

        if sla_filters:
            sla_conditions = []
            sla_map = {
                "within_sla": SLAStatus.WITHIN_SLA,
                "at_risk": SLAStatus.AT_RISK,
                "critical": SLAStatus.CRITICAL,
                "breached": None,
                "paused": None,
                "met": None,
            }
            for sla_val in sla_filters:
                if sla_val == "breached":
                    sla_conditions.append(TicketHistory.sla_breached == True)  # noqa: E712
                elif sla_val == "paused":
                    need_sla_join = True
                    sla_conditions.append(SLATracker.paused == True)  # noqa: E712
                elif sla_val == "met":
                    need_sla_join = True
                    sla_conditions.append(
                        and_(
                            SLATracker.status == SLAStatus.WITHIN_SLA,
                            TicketHistory.status.in_([TicketStatus.RESOLVED, TicketStatus.CLOSED]),
                        )
                    )
                elif sla_val in sla_map and sla_map[sla_val]:
                    need_sla_join = True
                    sla_conditions.append(SLATracker.status == sla_map[sla_val])

            if sla_conditions:
                filters.append(or_(*sla_conditions))

        base_query = db.query(TicketHistory)
        if need_sla_join:
            base_query = base_query.join(
                SLATracker, SLATracker.ticket_id == TicketHistory.id, isouter=True
            )

        if current_user.role == UserRole.VIEWER:
            team_member = (
                db.query(TeamMember).filter(TeamMember.user_id == current_user.id).first()
            )
            if team_member:
                viewer_filter = or_(
                    TicketHistory.assigned_to_id == team_member.id,
                    TicketHistory.id.in_(
                        db.query(TicketCollaboration.ticket_id)
                            .filter(TicketCollaboration.team_member_id == team_member.id)
                            .filter(TicketCollaboration.is_active == True)  # noqa: E712
                    ),
                )
                filters.append(viewer_filter)
            else:
                filters.append(TicketHistory.id == -1)

        filtered_query = base_query.filter(*filters)
        total = filtered_query.distinct(TicketHistory.id).count()

        tickets = (
            filtered_query.order_by(TicketHistory.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        attachments_by_ticket = hydrate_ticket_issues(db, tickets)

        ticket_ids = [ticket.id for ticket in tickets]
        sla_trackers = (
            db.query(SLATracker).filter(SLATracker.ticket_id.in_(ticket_ids)).all()
            if ticket_ids
            else []
        )
        sla_by_ticket = {tracker.ticket_id: tracker for tracker in sla_trackers}

        active_session_by_ticket: Dict[int, WorkSession] = {}
        if ticket_ids:
            active_sessions = db.query(WorkSession).filter(
                WorkSession.ticket_id.in_(ticket_ids),
                WorkSession.is_active == True,  # noqa: E712
            ).all()
            for session in active_sessions:
                existing = active_session_by_ticket.get(session.ticket_id)
                if not existing:
                    active_session_by_ticket[session.ticket_id] = session
                    continue

                existing_priority = 0 if existing.session_type == SessionType.ACTIVE_WORK else 1
                new_priority = 0 if session.session_type == SessionType.ACTIVE_WORK else 1
                if new_priority < existing_priority:
                    active_session_by_ticket[session.ticket_id] = session

        work_summaries_by_ticket: Dict[int, Dict[str, Any]] = {}
        for ticket_id in ticket_ids:
            summary = build_work_summary(db, ticket_id)
            if summary:
                work_summaries_by_ticket[ticket_id] = summary

        status_breakdown = {
            _enum_value(status): count
            for status, count in (
                filtered_query.with_entities(TicketHistory.status, func.count(TicketHistory.id))
                .group_by(TicketHistory.status)
                .all()
            )
        }

        priority_breakdown = {
            _enum_value(priority): count
            for priority, count in (
                filtered_query.with_entities(
                    TicketHistory.priority, func.count(TicketHistory.id)
                )
                .group_by(TicketHistory.priority)
                .all()
            )
        }

        applied_filter_summary = {
            "statuses": [_enum_value(status) for status in status_filters],
            "priorities": [_enum_value(priority) for priority in priority_filters],
            "team_levels": team_level_filters,
            "sla_statuses": sla_filters,
            "assigned_to_ids": assigned_to_filters,
            "categories": [_enum_value(category) for category in category_filters],
            "created_from": created_from_dt.isoformat() if created_from_dt else None,
            "created_to": created_to_dt.isoformat() if created_to_dt else None,
        }

        def serialize_ticket(ticket: TicketHistory) -> Dict[str, Any]:
            sla_tracker = sla_by_ticket.get(ticket.id)
            active_session = active_session_by_ticket.get(ticket.id)
            attachments = attachments_by_ticket.get(ticket.redmine_ticket_id, [])

            return {
                "id": ticket.id,
                "redmine_ticket_id": ticket.redmine_ticket_id,
                "subject": ticket.subject,
                "description": ticket.description,
                "attachments": attachments,
                "priority": _enum_value(ticket.priority),
                "status": _enum_value(ticket.status),
                "requester_name": ticket.requester_name,
                "sla_tracker": {
                    "id": sla_tracker.id,
                    "status": _enum_value(sla_tracker.status),
                    "time_remaining_minutes": sla_tracker.calculate_time_remaining("resolution"),
                    "completion_percentage": sla_tracker.get_completion_percentage("resolution"),
                    "paused": sla_tracker.paused,
                    "resolution_deadline": sla_tracker.resolution_deadline.isoformat()
                    if sla_tracker.resolution_deadline
                    else None,
                }
                if sla_tracker
                else None,
                "category": _enum_value(ticket.category) if ticket.category else None,
                "complexity": _enum_value(ticket.complexity) if ticket.complexity else None,
                "team_level": ticket.team_level,
                "assigned_to_id": ticket.assigned_to_id,
                "assigned_to": {
                    "id": ticket.assigned_to.id,
                    "name": ticket.assigned_to.name,
                }
                if ticket.assigned_to
                else None,
                "sla_breached": ticket.sla_breached,
                "created_at": ticket.created_at.isoformat() if ticket.created_at else None,
                "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
                "last_work_session_at": ticket.last_work_session_at.isoformat()
                if getattr(ticket, "last_work_session_at", None)
                else None,
                "total_work_minutes": int(ticket.total_work_minutes or 0),
                "total_waiting_minutes": int(ticket.total_waiting_minutes or 0),
                "total_idle_minutes": int(getattr(ticket, "total_idle_minutes", 0) or 0),
                "work_efficiency_percent": round(ticket.work_efficiency_percent, 2)
                if ticket.work_efficiency_percent is not None
                else None,
                "resolution_notes": ticket.resolution_notes,
                "active_session": {
                    "id": active_session.id,
                    "type": _enum_value(active_session.session_type),
                    "team_member_id": active_session.team_member_id,
                    "started_at": active_session.started_at.isoformat()
                    if active_session.started_at
                    else None,
                }
                if active_session
                else None,
                "work_summary": work_summaries_by_ticket.get(ticket.id),
                "redmine_url": ticket.redmine_url,
            }

        return {
            "tickets": [serialize_ticket(ticket) for ticket in tickets],
            "total": total,
            "limit": limit,
            "offset": offset,
            "filters": applied_filter_summary,
            "saved_filter": saved_filters_applied,
            "status_breakdown": status_breakdown,
            "priority_breakdown": priority_breakdown,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("❌ Failed to fetch tickets")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/tickets/{ticket_id}", tags=["Tickets"])
async def get_ticket(
    ticket_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return a single ticket with full context."""
    log_request(logger, request, current_user.id, f"GET /api/v1/tickets/{ticket_id}")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()

        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        if current_user.role == UserRole.VIEWER:
            team_member = (
                db.query(TeamMember).filter(TeamMember.user_id == current_user.id).first()
            )
            if not team_member:
                raise HTTPException(status_code=403, detail="Access denied")

            is_assigned = ticket.assigned_to_id == team_member.id
            is_collaborating = (
                db.query(TicketCollaboration)
                .filter(
                    TicketCollaboration.ticket_id == ticket.id,
                    TicketCollaboration.team_member_id == team_member.id,
                    TicketCollaboration.is_active == True,  # noqa: E712
                )
                .first()
            )

            if not (is_assigned or is_collaborating):
                raise HTTPException(status_code=403, detail="Access denied")

        sla_tracker = db.query(SLATracker).filter(SLATracker.ticket_id == ticket.id).first()
        comments = (
            db.query(TicketComment)
            .filter(TicketComment.ticket_id == ticket.id)
            .order_by(TicketComment.created_at.asc())
            .all()
        )

        redmine_service = RedmineService()
        issue = redmine_service.get_issue(ticket.redmine_ticket_id)
        attachments = issue.get("attachments", []) if issue else []
        if issue and not ticket.requester_name:
            author = issue.get("author") or {}
            author_name = author.get("name")
            if author_name:
                ticket.requester_name = author_name
                try:
                    db.commit()
                except Exception as commit_error:
                    db.rollback()
                    logger.warning(f"⚠️ Failed to update requester name: {commit_error}")

        work_summary = build_work_summary(db, ticket.id)
        active_session = work_summary.get("active_session") if work_summary else None

        return {
            "id": ticket.id,
            "redmine_ticket_id": ticket.redmine_ticket_id,
            "subject": ticket.subject,
            "description": ticket.description,
            "attachments": attachments,
            "priority": _enum_value(ticket.priority),
            "status": _enum_value(ticket.status),
            "category": _enum_value(ticket.category) if ticket.category else None,
            "complexity": _enum_value(ticket.complexity) if ticket.complexity else None,
            "team_level": ticket.team_level,
            "assigned_to_id": ticket.assigned_to_id,
            "assigned_to": {
                "id": ticket.assigned_to.id,
                "name": ticket.assigned_to.name,
            }
            if ticket.assigned_to
            else None,
            "sla_breached": ticket.sla_breached,
            "requester_name": ticket.requester_name,
            "resolution_notes": ticket.resolution_notes,
            "ai_analysis": ticket.ai_analysis,
            "created_at": ticket.created_at.isoformat() if ticket.created_at else None,
            "updated_at": ticket.updated_at.isoformat() if ticket.updated_at else None,
            "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
            "redmine_url": ticket.redmine_url,
            "sla_tracker": {
                "id": sla_tracker.id,
                "status": _enum_value(sla_tracker.status),
                "time_remaining_minutes": sla_tracker.calculate_time_remaining("resolution"),
                "completion_percentage": sla_tracker.get_completion_percentage("resolution"),
                "paused": sla_tracker.paused,
                "resolution_deadline": sla_tracker.resolution_deadline.isoformat()
                if sla_tracker.resolution_deadline
                else None,
            }
            if sla_tracker
            else None,
            "comments": [
                {
                    "id": comment.id,
                    "ticket_id": comment.ticket_id,
                    "author_id": comment.author_id,
                    "author_name": comment.author.name if comment.author else None,
                    "content": comment.content,
                    "comment_type": _enum_value(comment.comment_type),
                    "created_at": comment.created_at.isoformat() if comment.created_at else None,
                    "updated_at": comment.updated_at.isoformat() if comment.updated_at else None,
                    "edited": comment.is_edited,
                }
                for comment in comments
            ],
            "work_summary": work_summary,
            "active_session": active_session,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("❌ Failed to fetch ticket")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/tickets/process", tags=["Tickets"])
async def process_ticket(
    user: User = Depends(get_current_user),
    request: Request = None,
    ticket_data: dict = None,
    db: Session = Depends(get_db)
):
    """
    Process tickets from Redmine - Requires: Any authenticated user

    If ticket_data is provided: Process that specific ticket
    If no ticket_data: Auto-assign unassigned tickets (scheduler mode)
    """
    log_request(logger, request, user.id, "POST /api/v1/tickets/process")
    try:
        # SCHEDULER MODE: No data provided, auto-assign unassigned tickets
        if ticket_data is None:
            logger.info("🔄 Scheduler mode: Auto-assigning unassigned tickets...")
            processed_count = 0
            assigned_count = 0

            # Find all NEW tickets that need assignment
            unassigned_tickets = db.query(TicketHistory).filter(
                TicketHistory.status == TicketStatus.NEW,
                TicketHistory.assigned_to_id == None
            ).limit(50).all()

            logger.info(f"📋 Found {len(unassigned_tickets)} unassigned tickets")

            for ticket in unassigned_tickets:
                try:
                    # Find best assignee based on workload
                    team_level = ticket.team_level or "L1"

                    # Get all active team members for this level
                    members = db.query(TeamMember).filter(
                        TeamMember.team_level == team_level,
                        TeamMember.active == True
                    ).all()

                    if not members:
                        logger.warning(f"⚠️ No active {team_level} members available")
                        processed_count += 1
                        continue

                    # Use smart routing with multi-factor scoring
                    best_assignee, confidence, reasons = smart_route_ticket(
                        ticket=ticket,
                        available_members=members,
                        db=db,
                        ticket_category=ticket.category.value if ticket.category else None
                    )

                    if not best_assignee:
                        logger.warning(f"⚠️ No available {team_level} member for ticket #{ticket.id}: {', '.join(reasons)}")
                        processed_count += 1
                        continue

                    logger.info(f"🎯 Smart routing selected {best_assignee.name} (confidence: {confidence:.2f}): {', '.join(reasons)}")

                    # Assign ticket
                    ticket.assigned_to_id = best_assignee.id
                    ticket.status = TicketStatus.ASSIGNED
                    ticket.assigned_at = datetime.now(timezone.utc)

                    db.commit()
                    assigned_count += 1

                    # Get current workload for logging
                    current_workload = db.query(TicketHistory).filter(
                        TicketHistory.assigned_to_id == best_assignee.id,
                        TicketHistory.status.in_([TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS])
                    ).count()

                    logger.info(f"✅ Assigned ticket #{ticket.id} to {best_assignee.name} (workload: {current_workload}/{best_assignee.max_tickets})")

                    processed_count += 1

                except Exception as e:
                    logger.error(f"❌ Failed to assign ticket #{ticket.id}: {e}")
                    db.rollback()
                    continue

            logger.info(f"✅ Scheduler processed {processed_count} tickets, assigned {assigned_count}")

            return {
                "success": True,
                "processed": processed_count,
                "assigned": assigned_count,
                "message": "Ticket processing complete"
            }

        # MANUAL MODE: Process specific ticket with provided data
        # Create ticket
        ticket = TicketHistory(
            redmine_ticket_id=ticket_data.get("redmine_ticket_id"),
            subject=ticket_data.get("subject"),
            description=ticket_data.get("description"),
            priority=TicketPriority(ticket_data.get("priority", "P3(Medium)")),
            team_level="L1",
            status=TicketStatus.NEW,
            environment=ticket_data.get("environment", "prod")
        )

        # AI Analysis (optional)
        llm_service = EnhancedLLMService()
        analysis = llm_service.analyze_ticket(ticket_data)

        if analysis.get("category"):
            ticket.category = TicketCategory(analysis["category"])
        if analysis.get("complexity"):
            ticket.complexity = ComplexityLevel(analysis["complexity"])
        if analysis.get("estimated_hours"):
            ticket.estimated_resolution_hours = analysis["estimated_hours"]
        ticket.ai_analysis = analysis.get("action_plan", "")

        db.add(ticket)
        db.commit()
        db.refresh(ticket)

        logger.info(f"✅ Created ticket {ticket.redmine_ticket_id}")

        return {
            "success": True,
            "ticket_id": ticket.id,
            "message": "Ticket processed successfully"
        }

    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to process ticket: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.put("/api/v1/tickets/{ticket_id}", tags=["Tickets"])
async def update_ticket(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    update_data: dict = None,
    db: Session = Depends(get_db)
):
    """Update ticket - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"PUT /api/v1/tickets/{ticket_id}")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()

        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        # Update fields
        if "status" in update_data:
            ticket.status = TicketStatus(update_data["status"])
        if "priority" in update_data:
            ticket.priority = TicketPriority(update_data["priority"])
        if "assigned_to_id" in update_data:
            ticket.assigned_to_id = update_data["assigned_to_id"]
            ticket.assigned_at = datetime.now(timezone.utc)

        db.commit()
        db.refresh(ticket)

        logger.info(f"✅ Updated ticket {ticket_id}")

        return {
            "success": True,
            "message": "Ticket updated successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to update ticket: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/tickets/{ticket_id}/resolve", tags=["Tickets"])
async def resolve_ticket(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    resolution_data: dict = None,
    db: Session = Depends(get_db)
):
    """Resolve ticket - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"POST /api/v1/tickets/{ticket_id}/resolve")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()

        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        ticket.status = TicketStatus.RESOLVED
        ticket.resolved_at = datetime.now(timezone.utc)
        ticket.resolution_notes = resolution_data.get("notes", "")

        # Update Redmine
        redmine = RedmineService()
        redmine.update_issue(
            ticket.redmine_ticket_id,
            status_id=3,  # Resolved
            notes=ticket.resolution_notes
        )

        db.commit()

        logger.info(f"✅ Resolved ticket {ticket_id}")

        return {
            "success": True,
            "message": "Ticket resolved successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to resolve ticket: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/tickets/{ticket_id}/comments", tags=["Comments"])
async def get_comments(
    ticket_id: int,
    comment_type: Optional[str] = None,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Get ticket comments - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"GET /api/v1/tickets/{ticket_id}/comments")
    try:
        query = db.query(TicketComment).filter(TicketComment.ticket_id == ticket_id)
        if comment_type:
            try:
                comment_enum = CommentType(comment_type)
                query = query.filter(TicketComment.comment_type == comment_enum)
            except ValueError:
                pass

        comments = query.order_by(TicketComment.created_at.asc()).all()

        return {
            "ticket_id": ticket_id,
            "total": len(comments),
            "comments": [
                {
                    "id": c.id,
                    "ticket_id": c.ticket_id,
                    "content": c.content,
                    "comment_type": _enum_value(c.comment_type),
                    "author_id": c.author_id,
                    "author_name": c.author.name if c.author else None,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                    "edited": c.is_edited
                }
                for c in comments
            ]
        }

    except Exception as e:
        logger.error(f"❌ Failed to fetch comments: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/tickets/{ticket_id}/comments", tags=["Comments"])
async def add_comment(
    ticket_id: int,
    content: str = Query(..., min_length=1),
    author_id: int = Query(..., ge=1),
    comment_type: str = Query("public"),
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Add comment to ticket - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"POST /api/v1/tickets/{ticket_id}/comments")
    try:
        try:
            comment_enum = CommentType(comment_type)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid comment_type")

        comment = TicketComment(
            ticket_id=ticket_id,
            author_id=author_id,
            content=content,
            comment_type=comment_enum
        )

        db.add(comment)
        db.commit()
        db.refresh(comment)

        logger.info(f"✅ Added comment to ticket {ticket_id}")

        return {
            "success": True,
            "comment": {
                "id": comment.id,
                "ticket_id": comment.ticket_id,
                "author_id": comment.author_id,
                "author_name": comment.author.name if comment.author else None,
                "content": comment.content,
                "comment_type": _enum_value(comment.comment_type),
                "created_at": comment.created_at.isoformat() if comment.created_at else None,
            }
        }

    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to add comment: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.put("/api/v1/comments/{comment_id}", tags=["Comments"])
async def update_comment(
    comment_id: int,
    content: str = Query(..., min_length=1),
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Update comment - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"PUT /api/v1/comments/{comment_id}")
    try:
        comment = db.query(TicketComment).filter(TicketComment.id == comment_id).first()

        if not comment:
            raise HTTPException(status_code=404, detail="Comment not found")

        comment.content = content
        comment.is_edited = True
        comment.updated_at = datetime.now(timezone.utc)

        db.commit()
        db.refresh(comment)

        return {
            "success": True,
            "comment": {
                "id": comment.id,
                "ticket_id": comment.ticket_id,
                "author_id": comment.author_id,
                "author_name": comment.author.name if comment.author else None,
                "content": comment.content,
                "comment_type": _enum_value(comment.comment_type),
                "created_at": comment.created_at.isoformat() if comment.created_at else None,
                "updated_at": comment.updated_at.isoformat() if comment.updated_at else None,
                "edited": comment.is_edited
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to update comment: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/v1/comments/{comment_id}", tags=["Comments"])
async def delete_comment(
    comment_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Delete comment - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"DELETE /api/v1/comments/{comment_id}")
    try:
        comment = db.query(TicketComment).filter(TicketComment.id == comment_id).first()

        if not comment:
            raise HTTPException(status_code=404, detail="Comment not found")

        ticket_id = comment.ticket_id

        db.delete(comment)
        db.commit()

        return {
            "success": True,
            "message": "Comment deleted successfully",
            "comment_id": comment_id,
            "ticket_id": ticket_id
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to delete comment: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.websocket("/ws/ticket/{ticket_id}")
async def ticket_websocket(websocket: WebSocket, ticket_id: str):
    """WebSocket endpoint for real-time ticket collaboration updates."""
    await ws_manager.connect(websocket, ticket_id)
    try:
        while True:
            message = await websocket.receive_text()
            payload = {
                "type": "message",
                "ticket_id": ticket_id,
                "message": message,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            await ws_manager.broadcast(ticket_id, payload)
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, ticket_id)

# ============================================================================
# WORK SESSION ENDPOINTS (CRITICAL FEATURE)
# ============================================================================

WAITING_SESSION_TYPES = {
    SessionType.WAITING_CUSTOMER,
    SessionType.WAITING_APPROVAL,
    SessionType.WAITING_DEPLOYMENT,
    SessionType.WAITING_EXTERNAL,
}

def _enum_value(value):
    """Return enum value if available"""
    return value.value if hasattr(value, "value") else value

@app.post("/api/v1/tickets/{ticket_id}/work/start", tags=["Work Sessions"])
async def start_work_session(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Start active work on a ticket - Requires: Any authenticated user

    Source: /backend/app/api/v1/work_sessions.py:111-145
    """
    log_request(logger, request, user.id, f"POST /api/v1/tickets/{ticket_id}/work/start")
    try:
        now = datetime.now(timezone.utc)

        # Get ticket
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        if not ticket.assigned_to_id:
            raise HTTPException(status_code=400, detail="Ticket must be assigned before starting work")

        member_id = ticket.assigned_to_id

        # Get or create work status
        work_status = db.query(EngineerWorkStatus).filter(
            EngineerWorkStatus.team_member_id == member_id
        ).first()

        if not work_status:
            work_status = EngineerWorkStatus(team_member_id=member_id)
            db.add(work_status)
            db.flush()

        # Check concurrent session limit
        if work_status.active_work_sessions_count >= work_status.max_concurrent_sessions:
            raise HTTPException(
                status_code=400,
                detail=f"Active work session limit reached ({work_status.max_concurrent_sessions} max). Pause another ticket first."
            )

        # Get next session number
        max_session = db.query(func.max(WorkSession.session_number)).filter(
            WorkSession.ticket_id == ticket_id
        ).scalar()
        session_number = (max_session or 0) + 1

        # Create work session
        work_session = WorkSession(
            ticket_id=ticket_id,
            team_member_id=member_id,
            session_type=SessionType.ACTIVE_WORK.value,
            is_active=True,
            session_number=session_number,
            started_at=now
        )
        db.add(work_session)
        db.flush()

        # Update ticket status
        ticket.status = TicketStatus.IN_PROGRESS
        if not ticket.work_started_at:
            ticket.work_started_at = now
        ticket.last_work_session_at = now

        # Update engineer status
        work_status.active_work_sessions_count += 1
        work_status.is_idle = False
        work_status.idle_since = None
        work_status.last_activity_at = now
        work_status.can_accept_work = (
            work_status.active_work_sessions_count < work_status.max_concurrent_sessions
        )

        db.commit()
        db.refresh(work_session)

        logger.info(f"✅ Started work session {work_session.id} for ticket {ticket_id}")

        return {
            "success": True,
            "ticket_id": ticket_id,
            "session_id": work_session.id,
            "ticket_status": _enum_value(ticket.status),
            "active_sessions_count": work_status.active_work_sessions_count,
            "can_accept_more_work": work_status.can_accept_work,
            "started_at": work_session.started_at.isoformat()
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to start work session: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/tickets/{ticket_id}/work/pause", tags=["Work Sessions"])
async def pause_work_session(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    payload: WorkPauseRequest = None,
    db: Session = Depends(get_db)
):
    """
    Pause active work and enter waiting state - Requires: Any authenticated user

    Source: /backend/app/api/v1/work_sessions.py:148-192

    Args:
        reason: waiting_customer, waiting_approval, waiting_deployment, waiting_external
        notes: Optional context
    """
    log_request(logger, request, user.id, f"POST /api/v1/tickets/{ticket_id}/work/pause")
    try:
        if not payload:
            raise HTTPException(status_code=400, detail="Pause request payload is required")

        reason = (payload.reason or "").strip()
        notes = payload.notes

        valid_reasons = {s.value for s in WAITING_SESSION_TYPES}
        if reason not in valid_reasons:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid pause reason '{payload.reason}'. Expected one of {sorted(valid_reasons)}"
            )

        now = datetime.now(timezone.utc)

        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        member_id = ticket.assigned_to_id
        if not member_id:
            raise HTTPException(status_code=400, detail="Ticket not assigned")

        # Find active work session
        active_session = db.query(WorkSession).filter(
            WorkSession.ticket_id == ticket_id,
            WorkSession.team_member_id == member_id,
            WorkSession.is_active == True,
            WorkSession.session_type == SessionType.ACTIVE_WORK.value
        ).first()

        if not active_session:
            raise HTTPException(status_code=404, detail="No active work session found")

        # End active session
        active_session.is_active = False
        active_session.ended_at = now
        if active_session.started_at:
            duration = (now - active_session.started_at).total_seconds() / 60
            active_session.duration_minutes = int(duration)

        # Create waiting session
        max_session = db.query(func.max(WorkSession.session_number)).filter(
            WorkSession.ticket_id == ticket_id
        ).scalar()

        waiting_session = WorkSession(
            ticket_id=ticket_id,
            team_member_id=member_id,
            session_type=reason,
            is_active=True,
            session_number=(max_session or 0) + 1,
            started_at=now,
            paused_reason=reason,
            notes=notes
        )
        db.add(waiting_session)

        # Update ticket status
        ticket.status = TicketStatus.PENDING

        # Update engineer status
        work_status = db.query(EngineerWorkStatus).filter(
            EngineerWorkStatus.team_member_id == member_id
        ).first()

        if work_status:
            work_status.active_work_sessions_count -= 1
            work_status.last_activity_at = now
            work_status.can_accept_work = (
                work_status.active_work_sessions_count < work_status.max_concurrent_sessions
            )

        db.commit()
        db.refresh(waiting_session)

        logger.info(f"✅ Paused work session for ticket {ticket_id}, reason: {reason}")

        return {
            "success": True,
            "ended_session": {
                "id": active_session.id,
                "type": active_session.session_type,
                "duration_minutes": active_session.duration_minutes
            },
            "waiting_session": {
                "id": waiting_session.id,
                "type": waiting_session.session_type,
                "started_at": waiting_session.started_at.isoformat()
            },
            "ticket_id": ticket_id
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to pause work session: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/tickets/{ticket_id}/work/resume", tags=["Work Sessions"])
async def resume_work_session(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Resume active work on a ticket - Requires: Any authenticated user

    Source: /backend/app/api/v1/work_sessions.py:194-232
    """
    log_request(logger, request, user.id, f"POST /api/v1/tickets/{ticket_id}/work/resume")
    try:
        now = datetime.now(timezone.utc)

        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        member_id = ticket.assigned_to_id
        if not member_id:
            raise HTTPException(status_code=400, detail="Ticket not assigned")

        # Find active waiting session
        waiting_session = db.query(WorkSession).filter(
            WorkSession.ticket_id == ticket_id,
            WorkSession.team_member_id == member_id,
            WorkSession.is_active == True,
            WorkSession.session_type.in_([s.value for s in WAITING_SESSION_TYPES])
        ).first()

        if not waiting_session:
            raise HTTPException(status_code=404, detail="No waiting session found to resume")

        # End waiting session
        waiting_session.is_active = False
        waiting_session.ended_at = now
        if waiting_session.started_at:
            duration = (now - waiting_session.started_at).total_seconds() / 60
            waiting_session.duration_minutes = int(duration)

        # Create new active session
        max_session = db.query(func.max(WorkSession.session_number)).filter(
            WorkSession.ticket_id == ticket_id
        ).scalar()

        new_session = WorkSession(
            ticket_id=ticket_id,
            team_member_id=member_id,
            session_type=SessionType.ACTIVE_WORK.value,
            is_active=True,
            session_number=(max_session or 0) + 1,
            started_at=now
        )
        db.add(new_session)

        # Update ticket status
        ticket.status = TicketStatus.IN_PROGRESS
        ticket.last_work_session_at = now

        # Update engineer status
        work_status = db.query(EngineerWorkStatus).filter(
            EngineerWorkStatus.team_member_id == member_id
        ).first()

        if work_status:
            work_status.active_work_sessions_count += 1
            work_status.last_activity_at = now
            work_status.can_accept_work = (
                work_status.active_work_sessions_count < work_status.max_concurrent_sessions
            )

        db.commit()
        db.refresh(new_session)

        logger.info(f"✅ Resumed work session for ticket {ticket_id}")

        return {
            "success": True,
            "ended_waiting_session": {
                "id": waiting_session.id,
                "type": waiting_session.session_type,
                "duration_minutes": waiting_session.duration_minutes
            },
            "active_session": {
                "id": new_session.id,
                "started_at": new_session.started_at.isoformat(),
                "type": new_session.session_type
            },
            "ticket_id": ticket_id
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to resume work session: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/tickets/{ticket_id}/work/summary", tags=["Work Sessions"])
async def get_work_summary(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Get complete work session summary for a ticket - Requires: Any authenticated user

    Source: /backend/app/api/v1/work_sessions.py:234-256
    """
    log_request(logger, request, user.id, f"GET /api/v1/tickets/{ticket_id}/work/summary")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        # Get all sessions for this ticket
        sessions = db.query(WorkSession).filter(
            WorkSession.ticket_id == ticket_id
        ).order_by(WorkSession.session_number).all()

        # Calculate totals
        total_active_minutes = 0
        total_waiting_minutes = 0
        active_session_count = 0
        waiting_session_count = 0

        session_list = []
        for session in sessions:
            duration = session.duration_minutes or 0

            if session.session_type == SessionType.ACTIVE_WORK.value:
                total_active_minutes += duration
                active_session_count += 1
            else:
                total_waiting_minutes += duration
                waiting_session_count += 1

            session_list.append({
                "id": session.id,
                "session_number": session.session_number,
                "type": session.session_type,
                "started_at": session.started_at.isoformat() if session.started_at else None,
                "ended_at": session.ended_at.isoformat() if session.ended_at else None,
                "duration_minutes": duration,
                "is_active": session.is_active,
                "notes": session.notes,
                "paused_reason": session.paused_reason
            })

        total_minutes = total_active_minutes + total_waiting_minutes
        work_efficiency = (total_active_minutes / total_minutes * 100) if total_minutes > 0 else 0

        logger.info(f"✅ Retrieved work summary for ticket {ticket_id}: {len(sessions)} sessions")

        return {
            "success": True,
            "ticket_id": ticket_id,
            "ticket_subject": ticket.subject,
            "summary": {
                "total_sessions": len(sessions),
                "active_work_sessions": active_session_count,
                "waiting_sessions": waiting_session_count,
                "total_active_minutes": total_active_minutes,
                "total_waiting_minutes": total_waiting_minutes,
                "total_minutes": total_minutes,
                "work_efficiency_percent": round(work_efficiency, 1),
                "total_active_hours": round(total_active_minutes / 60, 2),
                "total_waiting_hours": round(total_waiting_minutes / 60, 2)
            },
            "sessions": session_list
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get work summary: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/work/active", tags=["Work Sessions"])
async def get_active_work_sessions(
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Get all active work sessions - Requires: Any authenticated user

    Source: /backend/app/api/v1/work_sessions.py:258-278

    Returns active sessions across all engineers (for now - simplified version)
    """
    log_request(logger, request, user.id, "GET /api/v1/work/active")
    try:
        # Get all active sessions
        active_sessions = db.query(WorkSession).filter(
            WorkSession.is_active == True,
            WorkSession.session_type == SessionType.ACTIVE_WORK.value
        ).all()

        session_list = []
        for session in active_sessions:
            ticket = db.query(TicketHistory).filter(TicketHistory.id == session.ticket_id).first()
            member = db.query(TeamMember).filter(TeamMember.id == session.team_member_id).first()

            if ticket and member:
                duration = 0
                if session.started_at:
                    duration = int((datetime.now(timezone.utc) - session.started_at).total_seconds() / 60)

                session_list.append({
                    "session_id": session.id,
                    "ticket_id": ticket.id,
                    "redmine_ticket_id": ticket.redmine_ticket_id,
                    "ticket_subject": ticket.subject,
                    "ticket_priority": _enum_value(ticket.priority),
                    "member_id": member.id,
                    "member_name": member.name,
                    "started_at": session.started_at.isoformat() if session.started_at else None,
                    "duration_minutes": duration,
                    "session_type": session.session_type
                })

        logger.info(f"✅ Retrieved {len(session_list)} active work sessions")

        return {
            "success": True,
            "active_sessions": session_list,
            "count": len(session_list)
        }

    except Exception as e:
        logger.error(f"❌ Failed to get active sessions: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# COLLABORATION ENDPOINTS (CRITICAL FEATURE)
# ============================================================================

@app.post("/api/v1/collaboration/{ticket_id}/add", tags=["Collaboration"])
async def add_collaborator(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    data: dict = None,
    db: Session = Depends(get_db)
):
    """
    Add collaborator to ticket - Requires: Any authenticated user

    Source: /backend/app/main.py:1600-1634

    Body:
    {
        "team_member_id": 123,
        "role": "secondary" (optional: primary, secondary, consultant, observer)
    }
    """
    log_request(logger, request, user.id, f"POST /api/v1/collaboration/{ticket_id}/add")
    try:
        team_member_id = data.get("team_member_id")
        role = data.get("role", "secondary")

        if not team_member_id:
            raise HTTPException(status_code=400, detail="team_member_id is required")

        # Get ticket
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        # Get team member
        member = db.query(TeamMember).filter(TeamMember.id == team_member_id).first()
        if not member:
            raise HTTPException(status_code=404, detail="Team member not found")

        # Check if already collaborating
        existing = db.query(TicketCollaboration).filter(
            TicketCollaboration.ticket_id == ticket_id,
            TicketCollaboration.team_member_id == team_member_id,
            TicketCollaboration.is_active == True
        ).first()

        if existing:
            logger.warning(f"{member.name} already collaborating on ticket #{ticket.redmine_ticket_id}")
            return {"success": True, "collaboration_id": existing.id, "already_exists": True}

        # Create collaboration record
        collaboration = TicketCollaboration(
            ticket_id=ticket_id,
            team_member_id=team_member_id,
            role=role,
            is_active=True,
            joined_at=datetime.now(timezone.utc)
        )
        db.add(collaboration)

        # Update ticket flags
        ticket.is_collaborative = True
        active_collabs = db.query(TicketCollaboration).filter(
            TicketCollaboration.ticket_id == ticket_id,
            TicketCollaboration.is_active == True
        ).count()
        ticket.collaborator_count = active_collabs + 1

        db.commit()
        db.refresh(collaboration)

        logger.info(f"✅ Added {member.name} as {role} to ticket #{ticket.redmine_ticket_id}")

        return {
            "success": True,
            "collaboration_id": collaboration.id,
            "team_member": {
                "id": member.id,
                "name": member.name,
                "email": member.email
            },
            "role": role
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to add collaborator: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/v1/collaboration/{ticket_id}/remove/{team_member_id}", tags=["Collaboration"])
async def remove_collaborator(
    ticket_id: int,
    team_member_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Remove collaborator from ticket - Requires: Any authenticated user

    Source: /backend/app/main.py:1637-1650
    """
    log_request(logger, request, user.id, f"DELETE /api/v1/collaboration/{ticket_id}/remove/{team_member_id}")
    try:
        # Find active collaboration
        collaboration = db.query(TicketCollaboration).filter(
            TicketCollaboration.ticket_id == ticket_id,
            TicketCollaboration.team_member_id == team_member_id,
            TicketCollaboration.is_active == True
        ).first()

        if not collaboration:
            raise HTTPException(status_code=404, detail="No active collaboration found")

        # Mark as inactive
        collaboration.is_active = False
        collaboration.left_at = datetime.now(timezone.utc)

        # Update ticket collaborator count
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if ticket:
            active_collabs = db.query(TicketCollaboration).filter(
                TicketCollaboration.ticket_id == ticket_id,
                TicketCollaboration.is_active == True
            ).count()

            ticket.collaborator_count = active_collabs - 1

            if ticket.collaborator_count <= 0:
                ticket.is_collaborative = False
                ticket.collaborator_count = 0

        db.commit()

        logger.info(f"✅ Removed collaborator from ticket #{ticket.redmine_ticket_id if ticket else ticket_id}")

        return {"success": True}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Failed to remove collaborator: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/collaboration/{ticket_id}", tags=["Collaboration"])
async def get_collaboration_summary(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Get collaboration summary for ticket - Requires: Any authenticated user

    Source: /backend/app/main.py:1653-1658
    """
    log_request(logger, request, user.id, f"GET /api/v1/collaboration/{ticket_id}")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        # Get all active collaborators
        active_collaborations = db.query(TicketCollaboration).filter(
            TicketCollaboration.ticket_id == ticket_id,
            TicketCollaboration.is_active == True
        ).all()

        # Get past collaborators count
        past_collaborators = db.query(TicketCollaboration).filter(
            TicketCollaboration.ticket_id == ticket_id,
            TicketCollaboration.is_active == False
        ).count()

        # Build collaborators list
        collaborators_list = []
        total_time = 0.0
        total_comments = 0

        for collab in active_collaborations:
            member = collab.team_member
            if not member:
                continue

            team_level = member.team_level.value if hasattr(member.team_level, 'value') else str(member.team_level)

            collaborators_list.append({
                "id": collab.id,
                "ticket_id": collab.ticket_id,
                "team_member_id": collab.team_member_id,
                "team_member": {
                    "id": member.id,
                    "name": member.name,
                    "email": member.email,
                    "team_level": team_level
                },
                "role": collab.role,
                "joined_at": collab.joined_at.isoformat() if collab.joined_at else None,
                "left_at": collab.left_at.isoformat() if collab.left_at else None,
                "is_active": collab.is_active,
                "comments_count": collab.comments_count or 0,
                "time_spent_hours": collab.time_spent_hours or 0.0
            })

            total_time += (collab.time_spent_hours or 0.0)
            total_comments += (collab.comments_count or 0)

        # Get primary assignee
        primary_assignee = None
        if ticket.assigned_to:
            primary_assignee = {
                "id": ticket.assigned_to.id,
                "name": ticket.assigned_to.name,
                "email": ticket.assigned_to.email
            }

        logger.info(f"✅ Retrieved collaboration summary for ticket #{ticket.redmine_ticket_id}: {len(collaborators_list)} active")

        return {
            "success": True,
            "ticket_id": ticket.redmine_ticket_id,
            "is_collaborative": ticket.is_collaborative,
            "active_collaborators": len(collaborators_list),
            "past_collaborators": past_collaborators,
            "total_collaborators": len(collaborators_list) + past_collaborators,
            "collaborators": collaborators_list,
            "total_time_spent_hours": round(total_time, 2),
            "total_comments": total_comments,
            "primary_assignee": primary_assignee
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get collaboration summary: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# LEGACY ENDPOINTS (Phase 2)
# ============================================================================

@app.post("/process-tickets", tags=["Tickets - Legacy"])
async def process_tickets_legacy(
    user: User = Depends(get_current_user),
    request: Request = None,
    ticket_data: dict = None,
    db: Session = Depends(get_db)
):
    """
    Legacy endpoint for backward compatibility - Requires: Any authenticated user

    Source: /backend/app/main.py:751-766

    DEPRECATED: Use /api/v1/tickets/process instead
    This endpoint exists for backward compatibility with old integrations
    """
    log_request(logger, request, user.id, "POST /process-tickets")
    try:
        logger.warning("⚠️ Legacy endpoint /process-tickets called - please update to /api/v1/tickets/process")

        if ticket_data:
            # Single ticket processing
            result = await process_ticket(ticket_data, db)
            return result
        else:
            # Batch processing mode (fetch from Redmine and process all)
            return {
                "success": True,
                "message": "Batch processing not yet implemented in microservices. Use single ticket mode with ticket_data parameter.",
                "processed": 0,
                "note": "For batch processing, call /api/v1/tickets/process with ticket_data for each ticket"
            }

    except Exception as e:
        logger.error(f"❌ Legacy process tickets failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# STARTUP
# ============================================================================

@app.on_event("startup")
async def startup_event():
    logger.info(f"🚀 Starting {settings.SERVICE_NAME} on port {settings.SERVICE_PORT}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=settings.SERVICE_PORT, reload=True)
