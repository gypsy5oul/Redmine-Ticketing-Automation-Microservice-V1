#!/usr/bin/env python3
"""
Escalation Service - Ticket escalation management

Port: 8007
Endpoints:
- POST /api/v1/escalations - Create escalation
- GET /api/v1/escalations/ticket/{id} - Get ticket escalations
- GET /api/v1/escalations/history - Get escalation history
"""

import os
import sys
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic_settings import BaseSettings
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey, Text, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, sessionmaker

# Add shared module
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
SHARED_PATH = os.path.abspath(os.path.join(CURRENT_DIR, "..", "..", "shared"))
if SHARED_PATH not in sys.path:
    sys.path.append(SHARED_PATH)

from shared.auth_utils import setup_logging, log_request, get_current_user, User
from shared.models.ticket import TicketHistory, TicketStatus, ComplexityLevel
from shared.models.team import TeamMember

class Settings(BaseSettings):
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql://devops_user:devops_password_change_this@postgres:5432/devops_tickets")
    SERVICE_NAME: str = "escalation-service"
    SERVICE_PORT: int = 8007

settings = Settings()

Base = declarative_base()
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class Escalation(Base):
    __tablename__ = "escalations"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("ticket_history.id"), index=True)
    from_user_id = Column(Integer, ForeignKey("team_members.id"))
    to_user_id = Column(Integer, ForeignKey("team_members.id"))
    from_level = Column(String(10))
    to_level = Column(String(10))
    reason = Column(Text)
    escalated_at = Column(DateTime(timezone=True), server_default=func.now())

app = FastAPI(title="Escalation Service", version="1.0.0")

# Setup enhanced logging
logger = setup_logging("escalation-service", os.getenv("LOG_LEVEL", "INFO"))

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
async def health_check():
    return {"service": settings.SERVICE_NAME, "status": "healthy"}


LEVEL_PROGRESSION = {
    "L1": "L2",
    "L2": "L3",
    "L3": None,
}

VALID_LEVELS = {"L1", "L2", "L3"}


def _get_next_level(level: Optional[str]) -> Optional[str]:
    if not level:
        return None
    return LEVEL_PROGRESSION.get(level.upper())


def _find_best_member(db: Session, team_level: str) -> Optional[TeamMember]:
    members = (
        db.query(TeamMember)
        .filter(TeamMember.team_level == team_level, TeamMember.active == True)  # noqa: E712
        .all()
    )

    best_member = None
    best_utilization = None

    for member in members:
        max_tickets = member.max_tickets or 8
        workload = (
            db.query(TicketHistory)
            .filter(
                TicketHistory.assigned_to_id == member.id,
                TicketHistory.status.in_([TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS]),
            )
            .count()
        )

        if workload >= max_tickets:
            continue

        utilization = workload / max_tickets if max_tickets else 1.0
        if best_member is None or utilization < best_utilization:
            best_member = member
            best_utilization = utilization

    return best_member


def _compute_escalation_check(db: Session, ticket: TicketHistory) -> Dict[str, Any]:
    reasons: List[str] = []
    confidence = 0.0

    if getattr(ticket, "sla_breached", False):
        reasons.append("SLA breached")
        confidence += 0.4

    if ticket.assigned_at:
        hours_elapsed = (datetime.now(timezone.utc) - ticket.assigned_at).total_seconds() / 3600
        if hours_elapsed > 24:
            reasons.append(f"Open for {int(hours_elapsed)} hours")
            confidence += 0.2

    if ticket.assigned_to_id:
        assignee_workload = (
            db.query(TicketHistory)
            .filter(
                TicketHistory.assigned_to_id == ticket.assigned_to_id,
                TicketHistory.status.in_([TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS]),
            )
            .count()
        )
        assignee = db.query(TeamMember).filter(TeamMember.id == ticket.assigned_to_id).first()
        max_tickets = (assignee.max_tickets if assignee else 8) or 8
        if assignee_workload >= max_tickets:
            reasons.append("Assignee at capacity")
            confidence += 0.2

    if ticket.complexity in {ComplexityLevel.COMPLEX, ComplexityLevel.CRITICAL}:
        reasons.append(f"High complexity ({ticket.complexity.value})")
        confidence += 0.2

    escalation_recommended = confidence >= 0.5
    recommended_level = _get_next_level(ticket.team_level) if escalation_recommended else ticket.team_level

    return {
        "escalation_recommended": escalation_recommended,
        "reasons": reasons,
        "confidence": min(confidence, 1.0),
        "recommended_level": recommended_level,
        "current_level": ticket.team_level,
    }

@app.post("/api/v1/escalations", tags=["Escalation"])
async def create_escalation(
    user: User = Depends(get_current_user),
    request: Request = None,
    data: dict = None,
    db: Session = Depends(get_db)
):
    """Create escalation - Requires: Any authenticated user"""
    log_request(logger, request, user.id, "POST /api/v1/escalations")
    try:
        escalation = Escalation(
            ticket_id=data.get("ticket_id"),
            from_user_id=data.get("from_user_id"),
            to_user_id=data.get("to_user_id"),
            from_level=data.get("from_level"),
            to_level=data.get("to_level"),
            reason=data.get("reason", "")
        )
        db.add(escalation)
        db.commit()
        db.refresh(escalation)
        
        logger.info(f"✅ Escalation created: ticket {data.get('ticket_id')} from {data.get('from_level')} to {data.get('to_level')}")
        return {"success": True, "escalation_id": escalation.id}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/escalation/{ticket_id}/manual", tags=["Escalation"])
async def manual_escalate(
    ticket_id: int,
    data: Dict[str, Any],
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Compatibility endpoint for the frontend.
    Escalates a ticket to the requested level/member and records an escalation row.
    """
    log_request(logger, request, user.id, f"POST /api/v1/escalation/{ticket_id}/manual")
    try:
        to_level = (data.get("to_team_level") or "").upper()
        reason = data.get("reason", "manual_request")
        notes = data.get("notes", "")
        to_member_id = data.get("to_member_id")

        if to_level not in VALID_LEVELS:
            raise HTTPException(status_code=400, detail="Invalid to_team_level")

        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        from_level = ticket.team_level
        if from_level == to_level:
            raise HTTPException(status_code=400, detail="Ticket is already at the requested level")

        target_member = None
        if to_member_id:
            target_member = db.query(TeamMember).filter(TeamMember.id == to_member_id).first()
            if not target_member or target_member.team_level != to_level:
                raise HTTPException(status_code=400, detail="Invalid target team member")
        else:
            target_member = _find_best_member(db, to_level)
            if not target_member:
                raise HTTPException(status_code=400, detail=f"No available {to_level} members")
            to_member_id = target_member.id

        escalation = Escalation(
            ticket_id=ticket.id,
            from_user_id=ticket.assigned_to_id,
            to_user_id=to_member_id,
            from_level=from_level,
            to_level=to_level,
            reason=f"{reason}: {notes}" if notes else reason,
        )
        db.add(escalation)

        ticket.team_level = to_level
        ticket.assigned_to_id = to_member_id
        ticket.escalation_count = (ticket.escalation_count or 0) + 1
        ticket.escalated = True

        db.commit()
        db.refresh(escalation)

        logger.info(
            f"✅ Manual escalation for ticket {ticket_id}: {from_level} → {to_level} by {user.username}"
        )

        return {
            "success": True,
            "escalation_id": escalation.id,
            "from_level": from_level,
            "to_level": to_level,
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Manual escalation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/escalations/ticket/{ticket_id}", tags=["Escalation"])
async def get_ticket_escalations(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Get escalations for ticket - Requires: Any authenticated user"""
    log_request(logger, request, user.id, f"GET /api/v1/escalations/ticket/{ticket_id}")
    try:
        escalations = db.query(Escalation).filter(Escalation.ticket_id == ticket_id).all()
        return {
            "success": True,
            "count": len(escalations),
            "escalations": [
                {
                    "id": e.id,
                    "from_user_id": e.from_user_id,
                    "to_user_id": e.to_user_id,
                    "from_level": e.from_level,
                    "to_level": e.to_level,
                    "reason": e.reason,
                    "escalated_at": e.escalated_at.isoformat() if e.escalated_at else None
                }
                for e in escalations
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/escalation/{ticket_id}/check", tags=["Escalation"])
async def check_escalation_needed(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Compatibility endpoint to mirror monolith escalation checks."""
    log_request(logger, request, user.id, f"GET /api/v1/escalation/{ticket_id}/check")
    try:
        ticket = db.query(TicketHistory).filter(TicketHistory.id == ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        result = _compute_escalation_check(db, ticket)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Escalation check failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/escalation/{ticket_id}/history", tags=["Escalation"])
async def get_escalation_history_legacy(
    ticket_id: int,
    user: User = Depends(get_current_user),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """Return escalation history for a ticket (legacy path)."""
    log_request(logger, request, user.id, f"GET /api/v1/escalation/{ticket_id}/history")
    try:
        escalations = (
            db.query(Escalation)
            .filter(Escalation.ticket_id == ticket_id)
            .order_by(Escalation.escalated_at.desc())
            .all()
        )
        return {
            "ticket_id": ticket_id,
            "escalations": [
                {
                    "id": e.id,
                    "from_level": e.from_level,
                    "to_level": e.to_level,
                    "reason": e.reason,
                    "escalated_at": e.escalated_at.isoformat() if e.escalated_at else None,
                }
                for e in escalations
            ],
        }
    except Exception as e:
        logger.error(f"❌ Failed to fetch escalation history: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/v1/escalations/history", tags=["Escalation"])
async def get_escalation_history(
    user: User = Depends(get_current_user),
    request: Request = None,
    limit: int = 50,
    db: Session = Depends(get_db)
):
    """Get escalation history - Requires: Any authenticated user"""
    log_request(logger, request, user.id, "GET /api/v1/escalations/history")
    try:
        escalations = db.query(Escalation).order_by(Escalation.escalated_at.desc()).limit(limit).all()
        return {
            "success": True,
            "count": len(escalations),
            "history": [
                {
                    "ticket_id": e.ticket_id,
                    "from_level": e.from_level,
                    "to_level": e.to_level,
                    "escalated_at": e.escalated_at.isoformat() if e.escalated_at else None
                }
                for e in escalations
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=settings.SERVICE_PORT, reload=True)
