#!/usr/bin/env python3
"""
Notification Service - Google Chat, Slack notifications with deduplication

Port: 8012
Features:
- Assignment notifications
- SLA alerts (warning, critical, breach)
- Escalation notifications
- Daily summaries
- Capacity alerts
- Notification deduplication (Redis)

Source: /backend/app/services/notification_service.py
"""

import os
import sys
import json
import hashlib
import requests
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional, List
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
import redis

# Import shared auth and logging utilities
from shared.auth_utils import (
    setup_logging,
    log_request,
    log_error,
    get_current_user,
    require_admin,
    User
)

from shared.models.ticket import TicketHistory, TicketPriority, TicketStatus
from shared.models.team import TeamMember
from shared.models.sla import SLATracker, SLAStatus
from shared.models.escalation import Escalation

class Settings(BaseSettings):
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql://devops_user:devops_password_change_this@postgres:5432/devops_tickets")
    SERVICE_NAME: str = "notification-service"
    SERVICE_PORT: int = 8012

    # Redis for caching and deduplication
    REDIS_HOST: str = os.getenv("REDIS_HOST", "redis")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))

    # Google Chat
    GOOGLE_CHAT_WEBHOOK: str = os.getenv("GOOGLE_CHAT_WEBHOOK", "")
    GOOGLE_CHAT_ENABLED: bool = os.getenv("GOOGLE_CHAT_ENABLED", "false").lower() == "true"

    # Slack
    SLACK_WEBHOOK: str = os.getenv("SLACK_WEBHOOK", "")
    SLACK_ENABLED: bool = os.getenv("SLACK_ENABLED", "false").lower() == "true"

    # Redmine base URL for ticket links
    REDMINE_BASE_URL: str = os.getenv("REDMINE_BASE_URL", "https://techsupport.6dtech.co.in")

    # Deduplication window (minutes)
    NOTIFICATION_DEDUP_WINDOW: int = int(os.getenv("NOTIFICATION_DEDUP_WINDOW", "60"))

    class Config:
        env_file = ".env"

settings = Settings()

# Database
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Redis connection
redis_client = None
try:
    redis_client = redis.Redis(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        db=settings.REDIS_DB,
        decode_responses=True,
        socket_connect_timeout=5
    )
    redis_client.ping()
except Exception as e:
    print(f"⚠️ Redis connection failed: {e}")
    redis_client = None

# FastAPI app
app = FastAPI(
    title="Notification Service",
    description="Manages notifications across Google Chat, Slack, and other channels",
    version="1.0.0"
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Setup logging
logger = setup_logging(settings.SERVICE_NAME)

# Dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ============================================================================
# PYDANTIC MODELS
# ============================================================================

class AssignmentNotificationRequest(BaseModel):
    ticket_id: int
    assignee_id: int
    ai_analysis: Optional[str] = None

class SLAAlertRequest(BaseModel):
    ticket_id: int
    alert_type: str  # warning, critical, breach

class EscalationNotificationRequest(BaseModel):
    ticket_id: int
    escalation_id: int

class DailySummaryRequest(BaseModel):
    summary_date: str  # YYYY-MM-DD
    metrics: Dict

class CapacityAlertRequest(BaseModel):
    member_id: int
    current_tickets: int
    max_tickets: int
    utilization_percent: float

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def check_deduplication(notif_key: str) -> bool:
    """
    Check if notification was already sent (deduplication)
    Returns True if notification should be sent, False if duplicate
    """
    if not redis_client:
        return True  # If Redis unavailable, allow notification

    try:
        # Try to set the key atomically (only if it doesn't exist)
        notification_sent = redis_client.set(
            notif_key,
            "sent",
            nx=True,  # Only set if key doesn't exist
            ex=settings.NOTIFICATION_DEDUP_WINDOW * 60  # Expire in N minutes
        )

        if not notification_sent:
            logger.info(f"🔔 Notification already sent (key: {notif_key}), skipping")
            return False

        logger.debug(f"🔒 Acquired notification lock: {notif_key}")
        return True
    except Exception as e:
        logger.error(f"❌ Deduplication check failed: {e}")
        return True  # Allow notification if Redis fails

def release_lock(notif_key: str):
    """Release notification lock (in case of send failure)"""
    if redis_client:
        try:
            redis_client.delete(notif_key)
            logger.debug(f"🔓 Released notification lock: {notif_key}")
        except Exception as e:
            logger.error(f"❌ Failed to release lock: {e}")

def send_google_chat(message: Dict) -> bool:
    """Send message to Google Chat"""
    if not settings.GOOGLE_CHAT_ENABLED or not settings.GOOGLE_CHAT_WEBHOOK:
        logger.debug("Google Chat disabled or webhook not configured")
        return True  # Return True to not block other operations

    try:
        response = requests.post(
            settings.GOOGLE_CHAT_WEBHOOK,
            json=message,
            timeout=10
        )

        if response.status_code == 200:
            logger.info("✅ Sent Google Chat notification")
            return True
        else:
            logger.error(f"❌ Google Chat failed: {response.status_code} {response.text}")
            return False
    except Exception as e:
        logger.error(f"❌ Google Chat error: {e}")
        return False

def send_slack(message: Dict) -> bool:
    """Send message to Slack"""
    if not settings.SLACK_ENABLED or not settings.SLACK_WEBHOOK:
        logger.debug("Slack disabled or webhook not configured")
        return True

    try:
        response = requests.post(
            settings.SLACK_WEBHOOK,
            json=message,
            timeout=10
        )

        if response.status_code == 200:
            logger.info("✅ Sent Slack notification")
            return True
        else:
            logger.error(f"❌ Slack failed: {response.status_code} {response.text}")
            return False
    except Exception as e:
        logger.error(f"❌ Slack error: {e}")
        return False

def build_redmine_url(ticket_id: int) -> str:
    """Build Redmine issue URL"""
    return f"{settings.REDMINE_BASE_URL}/issues/{ticket_id}"

def get_priority_emoji(priority: str) -> str:
    """Get emoji for priority"""
    priority_emojis = {
        "P1": "🔴",
        "P2": "🟠",
        "P3": "🟡",
        "P4": "🟢",
        "P5": "⚪"
    }
    return priority_emojis.get(priority, "⚫")

# ============================================================================
# NOTIFICATION BUILDERS
# ============================================================================

def build_assignment_notification(
    ticket: TicketHistory,
    assignee: TeamMember,
    ai_analysis: Optional[str] = None
) -> Dict:
    """Build Google Chat card for assignment notification"""

    priority_emoji = get_priority_emoji(ticket.priority.value if ticket.priority else "P3")
    ticket_url = build_redmine_url(ticket.redmine_ticket_id)

    widgets = [
        {
            "keyValue": {
                "topLabel": "Assigned To",
                "content": assignee.name,
                "icon": "PERSON"
            }
        },
        {
            "keyValue": {
                "topLabel": "Priority",
                "content": f"{priority_emoji} {ticket.priority.value if ticket.priority else 'P3'}",
                "icon": "BOOKMARK"
            }
        },
        {
            "keyValue": {
                "topLabel": "Category",
                "content": ticket.category.value if ticket.category else "Other"
            }
        },
        {
            "keyValue": {
                "topLabel": "Complexity",
                "content": ticket.complexity.value.title() if ticket.complexity else "Moderate"
            }
        },
        {
            "textParagraph": {
                "text": f"<b>Subject:</b> {ticket.subject}"
            }
        }
    ]

    # Add AI analysis if available
    if ai_analysis:
        widgets.append({
            "textParagraph": {
                "text": f"<b>AI Analysis:</b><br>{ai_analysis[:500]}"  # Limit length
            }
        })

    # Add action button
    widgets.append({
        "buttons": [
            {
                "textButton": {
                    "text": "VIEW TICKET",
                    "onClick": {
                        "openLink": {
                            "url": ticket_url
                        }
                    }
                }
            },
            {
                "textButton": {
                    "text": "ACCEPT",
                    "onClick": {
                        "openLink": {
                            "url": ticket_url
                        }
                    }
                }
            }
        ]
    })

    message = {
        "text": f"🎫 New Ticket Assigned - #{ticket.redmine_ticket_id}",
        "cards": [{
            "header": {
                "title": f"🎫 New Ticket Assignment",
                "subtitle": f"Ticket #{ticket.redmine_ticket_id}"
            },
            "sections": [{
                "widgets": widgets
            }]
        }]
    }

    return message

def build_sla_warning_notification(ticket: TicketHistory, tracker: SLATracker) -> Dict:
    """Build SLA warning alert (80% consumed)"""

    ticket_url = build_redmine_url(ticket.redmine_ticket_id)
    priority_emoji = get_priority_emoji(ticket.priority.value if ticket.priority else "P3")

    # Calculate remaining time
    if tracker.resolution_deadline:
        remaining = tracker.resolution_deadline - datetime.now(timezone.utc)
        remaining_minutes = int(remaining.total_seconds() / 60)
    else:
        remaining_minutes = 0

    message = {
        "text": f"⚠️ SLA WARNING - Ticket #{ticket.redmine_ticket_id}",
        "cards": [{
            "header": {
                "title": "⚠️ SLA Warning Alert",
                "subtitle": f"Ticket #{ticket.redmine_ticket_id} - {remaining_minutes}min remaining"
            },
            "sections": [{
                "widgets": [
                    {
                        "keyValue": {
                            "topLabel": "Status",
                            "content": "80% SLA Time Consumed",
                            "contentMultiline": False,
                            "icon": "CLOCK"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Priority",
                            "content": f"{priority_emoji} {ticket.priority.value if ticket.priority else 'P3'}",
                            "icon": "BOOKMARK"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Assigned To",
                            "content": ticket.assigned_to.name if ticket.assigned_to else "Unassigned"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Time Remaining",
                            "content": f"{remaining_minutes} minutes",
                            "icon": "CLOCK"
                        }
                    },
                    {
                        "textParagraph": {
                            "text": f"<b>Subject:</b> {ticket.subject}"
                        }
                    },
                    {
                        "buttons": [
                            {
                                "textButton": {
                                    "text": "VIEW TICKET",
                                    "onClick": {
                                        "openLink": {
                                            "url": ticket_url
                                        }
                                    }
                                }
                            }
                        ]
                    }
                ]
            }]
        }]
    }

    return message

def build_sla_critical_notification(ticket: TicketHistory, tracker: SLATracker) -> Dict:
    """Build SLA critical alert (90% consumed)"""

    ticket_url = build_redmine_url(ticket.redmine_ticket_id)
    priority_emoji = get_priority_emoji(ticket.priority.value if ticket.priority else "P3")

    if tracker.resolution_deadline:
        remaining = tracker.resolution_deadline - datetime.now(timezone.utc)
        remaining_minutes = int(remaining.total_seconds() / 60)
    else:
        remaining_minutes = 0

    message = {
        "text": f"🔴 SLA CRITICAL - Ticket #{ticket.redmine_ticket_id}",
        "cards": [{
            "header": {
                "title": "🔴 SLA CRITICAL ALERT",
                "subtitle": f"Ticket #{ticket.redmine_ticket_id} - {remaining_minutes}min remaining"
            },
            "sections": [{
                "widgets": [
                    {
                        "keyValue": {
                            "topLabel": "⚠️ URGENT",
                            "content": "90% SLA Time Consumed - Immediate Action Required",
                            "contentMultiline": True,
                            "icon": "DESCRIPTION"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Priority",
                            "content": f"{priority_emoji} {ticket.priority.value if ticket.priority else 'P3'}",
                            "icon": "BOOKMARK"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Assigned To",
                            "content": ticket.assigned_to.name if ticket.assigned_to else "Unassigned"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Time Remaining",
                            "content": f"⏰ {remaining_minutes} minutes",
                            "icon": "CLOCK"
                        }
                    },
                    {
                        "textParagraph": {
                            "text": f"<b>Action Required:</b> Escalation recommended if resolution not possible within {remaining_minutes} minutes."
                        }
                    },
                    {
                        "buttons": [
                            {
                                "textButton": {
                                    "text": "VIEW TICKET",
                                    "onClick": {
                                        "openLink": {
                                            "url": ticket_url
                                        }
                                    }
                                }
                            }
                        ]
                    }
                ]
            }]
        }]
    }

    return message

def build_sla_breach_notification(ticket: TicketHistory) -> Dict:
    """Build SLA breach alert"""

    ticket_url = build_redmine_url(ticket.redmine_ticket_id)
    priority_emoji = get_priority_emoji(ticket.priority.value if ticket.priority else "P3")

    breach_minutes = ticket.sla_breach_minutes if hasattr(ticket, 'sla_breach_minutes') else 0

    message = {
        "text": f"🚨 SLA BREACH - Ticket #{ticket.redmine_ticket_id}",
        "cards": [{
            "header": {
                "title": "🚨 SLA BREACH",
                "subtitle": f"Ticket #{ticket.redmine_ticket_id} has breached SLA"
            },
            "sections": [{
                "widgets": [
                    {
                        "keyValue": {
                            "topLabel": "🚨 BREACH ALERT",
                            "content": f"SLA breached by {breach_minutes} minutes",
                            "contentMultiline": True,
                            "icon": "DESCRIPTION"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Priority",
                            "content": f"{priority_emoji} {ticket.priority.value if ticket.priority else 'P3'}"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Environment",
                            "content": ticket.environment or "Not specified"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Assigned To",
                            "content": ticket.assigned_to.name if ticket.assigned_to else "Unassigned"
                        }
                    },
                    {
                        "textParagraph": {
                            "text": f"<b>Subject:</b> {ticket.subject}"
                        }
                    },
                    {
                        "textParagraph": {
                            "text": "<b>Action:</b> Automatic escalation has been triggered."
                        }
                    },
                    {
                        "buttons": [
                            {
                                "textButton": {
                                    "text": "VIEW TICKET",
                                    "onClick": {
                                        "openLink": {
                                            "url": ticket_url
                                        }
                                    }
                                }
                            }
                        ]
                    }
                ]
            }]
        }]
    }

    return message

def build_escalation_notification(
    ticket: TicketHistory,
    escalation: Escalation,
    new_assignee: TeamMember
) -> Dict:
    """Build escalation notification"""

    ticket_url = build_redmine_url(ticket.redmine_ticket_id)
    priority_emoji = get_priority_emoji(ticket.priority.value if ticket.priority else "P3")

    message = {
        "text": f"🔼 TICKET ESCALATED - #{ticket.redmine_ticket_id}",
        "cards": [{
            "header": {
                "title": "🔼 Ticket Escalated",
                "subtitle": f"Ticket #{ticket.redmine_ticket_id} escalated to {escalation.to_team_level}"
            },
            "sections": [{
                "widgets": [
                    {
                        "keyValue": {
                            "topLabel": "Escalation Path",
                            "content": f"{escalation.from_team_level} → {escalation.to_team_level}",
                            "icon": "STAR"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Reason",
                            "content": escalation.reason.value.replace('_', ' ').title()
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "New Assignee",
                            "content": new_assignee.name,
                            "icon": "PERSON"
                        }
                    },
                    {
                        "keyValue": {
                            "topLabel": "Priority",
                            "content": f"{priority_emoji} {ticket.priority.value if ticket.priority else 'P3'}"
                        }
                    },
                    {
                        "textParagraph": {
                            "text": f"<b>Subject:</b> {ticket.subject}"
                        }
                    },
                    {
                        "buttons": [
                            {
                                "textButton": {
                                    "text": "VIEW TICKET",
                                    "onClick": {
                                        "openLink": {
                                            "url": ticket_url
                                        }
                                    }
                                }
                            }
                        ]
                    }
                ]
            }]
        }]
    }

    return message

# ============================================================================
# API ENDPOINTS
# ============================================================================

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    redis_status = "connected" if redis_client else "disconnected"

    return {
        "status": "healthy",
        "service": settings.SERVICE_NAME,
        "redis": redis_status,
        "google_chat_enabled": settings.GOOGLE_CHAT_ENABLED,
        "slack_enabled": settings.SLACK_ENABLED
    }

@app.post("/api/v1/notifications/assignment", tags=["Notifications"])
async def send_assignment_notification(
    request: Request,
    data: AssignmentNotificationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Send ticket assignment notification"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/assignment")

    try:
        # Get ticket and assignee
        ticket = db.query(TicketHistory).filter(TicketHistory.id == data.ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        assignee = db.query(TeamMember).filter(TeamMember.id == data.assignee_id).first()
        if not assignee:
            raise HTTPException(status_code=404, detail="Assignee not found")

        # Check deduplication
        notif_key = f"notification:assignment:{ticket.redmine_ticket_id}:{assignee.id}"
        if not check_deduplication(notif_key):
            return {"success": True, "message": "Notification already sent (deduplicated)"}

        # Build and send message
        message = build_assignment_notification(ticket, assignee, data.ai_analysis)

        success = True
        if settings.GOOGLE_CHAT_ENABLED:
            success &= send_google_chat(message)
        if settings.SLACK_ENABLED:
            success &= send_slack(message)

        if not success:
            release_lock(notif_key)
            raise HTTPException(status_code=500, detail="Failed to send notification")

        logger.info(f"✅ Assignment notification sent for ticket #{ticket.redmine_ticket_id}")

        return {"success": True, "message": "Notification sent successfully"}

    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send assignment notification")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/notifications/sla-alert", tags=["Notifications"])
async def send_sla_alert(
    request: Request,
    data: SLAAlertRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Send SLA alert notification"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/sla-alert")

    try:
        # Get ticket and SLA tracker
        ticket = db.query(TicketHistory).filter(TicketHistory.id == data.ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        tracker = db.query(SLATracker).filter(SLATracker.ticket_id == data.ticket_id).first()
        if not tracker:
            raise HTTPException(status_code=404, detail="SLA tracker not found")

        # Check deduplication
        notif_key = f"notification:sla:{data.alert_type}:{ticket.redmine_ticket_id}"
        if not check_deduplication(notif_key):
            return {"success": True, "message": "Notification already sent (deduplicated)"}

        # Build message based on alert type
        if data.alert_type == "warning":
            message = build_sla_warning_notification(ticket, tracker)
        elif data.alert_type == "critical":
            message = build_sla_critical_notification(ticket, tracker)
        elif data.alert_type == "breach":
            message = build_sla_breach_notification(ticket)
        else:
            raise HTTPException(status_code=400, detail="Invalid alert type")

        # Send notification
        success = True
        if settings.GOOGLE_CHAT_ENABLED:
            success &= send_google_chat(message)
        if settings.SLACK_ENABLED:
            success &= send_slack(message)

        if not success:
            release_lock(notif_key)
            raise HTTPException(status_code=500, detail="Failed to send notification")

        logger.info(f"✅ SLA {data.alert_type} alert sent for ticket #{ticket.redmine_ticket_id}")

        return {"success": True, "message": f"SLA {data.alert_type} alert sent"}

    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send SLA alert")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/notifications/escalation", tags=["Notifications"])
async def send_escalation_notification(
    request: Request,
    data: EscalationNotificationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Send escalation notification"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/escalation")

    try:
        # Get ticket, escalation, and new assignee
        ticket = db.query(TicketHistory).filter(TicketHistory.id == data.ticket_id).first()
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        escalation = db.query(Escalation).filter(Escalation.id == data.escalation_id).first()
        if not escalation:
            raise HTTPException(status_code=404, detail="Escalation not found")

        new_assignee = db.query(TeamMember).filter(TeamMember.id == escalation.to_user_id).first()
        if not new_assignee:
            raise HTTPException(status_code=404, detail="New assignee not found")

        # Check deduplication
        notif_key = f"notification:escalation:{ticket.redmine_ticket_id}:{escalation.id}"
        if not check_deduplication(notif_key):
            return {"success": True, "message": "Notification already sent (deduplicated)"}

        # Build and send message
        message = build_escalation_notification(ticket, escalation, new_assignee)

        success = True
        if settings.GOOGLE_CHAT_ENABLED:
            success &= send_google_chat(message)
        if settings.SLACK_ENABLED:
            success &= send_slack(message)

        if not success:
            release_lock(notif_key)
            raise HTTPException(status_code=500, detail="Failed to send notification")

        logger.info(f"✅ Escalation notification sent for ticket #{ticket.redmine_ticket_id}")

        return {"success": True, "message": "Escalation notification sent"}

    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send escalation notification")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/notifications/daily-summary", tags=["Notifications"])
async def send_daily_summary(
    request: Request,
    data: DailySummaryRequest,
    user: User = Depends(get_current_user)
):
    """Send daily performance summary"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/daily-summary")

    try:
        metrics = data.metrics

        # Build summary message
        message = {
            "text": f"📊 Daily Summary - {data.summary_date}",
            "cards": [{
                "header": {
                    "title": "📊 Daily Performance Summary",
                    "subtitle": data.summary_date
                },
                "sections": [{
                    "widgets": [
                        {
                            "keyValue": {
                                "topLabel": "Tickets Resolved",
                                "content": str(metrics.get("tickets_resolved", 0)),
                                "icon": "STAR"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "SLA Compliance",
                                "content": f"{metrics.get('sla_compliance_rate', 0):.1f}%",
                                "icon": "CLOCK"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Avg Resolution Time",
                                "content": f"{metrics.get('avg_resolution_time', 0):.1f} hours"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Tickets Escalated",
                                "content": str(metrics.get("tickets_escalated", 0))
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Active Tickets",
                                "content": str(metrics.get("active_tickets", 0))
                            }
                        }
                    ]
                }]
            }]
        }

        # Send notification
        success = True
        if settings.GOOGLE_CHAT_ENABLED:
            success &= send_google_chat(message)
        if settings.SLACK_ENABLED:
            success &= send_slack(message)

        if not success:
            raise HTTPException(status_code=500, detail="Failed to send daily summary")

        logger.info(f"✅ Daily summary sent for {data.summary_date}")

        return {"success": True, "message": "Daily summary sent"}

    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send daily summary")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/notifications/capacity-alert", tags=["Notifications"])
async def send_capacity_alert(
    request: Request,
    data: CapacityAlertRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Send capacity alert for overloaded team member"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/capacity-alert")

    try:
        # Get team member
        member = db.query(TeamMember).filter(TeamMember.id == data.member_id).first()
        if not member:
            raise HTTPException(status_code=404, detail="Team member not found")

        # Build alert message
        message = {
            "text": f"⚠️ Capacity Alert - {member.name}",
            "cards": [{
                "header": {
                    "title": "⚠️ Team Capacity Alert",
                    "subtitle": f"{member.name} is at {data.utilization_percent:.0f}% capacity"
                },
                "sections": [{
                    "widgets": [
                        {
                            "keyValue": {
                                "topLabel": "Team Member",
                                "content": member.name,
                                "icon": "PERSON"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Team Level",
                                "content": member.team_level.value
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Current Load",
                                "content": f"{data.current_tickets}/{data.max_tickets} tickets"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Utilization",
                                "content": f"{data.utilization_percent:.0f}%",
                                "icon": "DESCRIPTION"
                            }
                        },
                        {
                            "textParagraph": {
                                "text": "<b>Action:</b> Consider load balancing or additional resources."
                            }
                        }
                    ]
                }]
            }]
        }

        # Send notification
        success = True
        if settings.GOOGLE_CHAT_ENABLED:
            success &= send_google_chat(message)
        if settings.SLACK_ENABLED:
            success &= send_slack(message)

        if not success:
            raise HTTPException(status_code=500, detail="Failed to send capacity alert")

        logger.info(f"✅ Capacity alert sent for {member.name}")

        return {"success": True, "message": "Capacity alert sent"}

    except HTTPException:
        raise
    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send capacity alert")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/notifications/test", tags=["Notifications"])
async def test_notification(
    request: Request,
    user: User = Depends(require_admin)
):
    """Test notification configuration (Admin only)"""
    log_request(logger, request, user.id, "POST /api/v1/notifications/test")

    try:
        message = {
            "text": "🧪 Test Notification",
            "cards": [{
                "header": {
                    "title": "🧪 Test Notification",
                    "subtitle": "Configuration Test"
                },
                "sections": [{
                    "widgets": [
                        {
                            "textParagraph": {
                                "text": "This is a test notification to verify your webhook configuration."
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Google Chat",
                                "content": "Enabled" if settings.GOOGLE_CHAT_ENABLED else "Disabled"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Slack",
                                "content": "Enabled" if settings.SLACK_ENABLED else "Disabled"
                            }
                        },
                        {
                            "keyValue": {
                                "topLabel": "Redis",
                                "content": "Connected" if redis_client else "Disconnected"
                            }
                        }
                    ]
                }]
            }]
        }

        results = {}

        if settings.GOOGLE_CHAT_ENABLED:
            results["google_chat"] = send_google_chat(message)

        if settings.SLACK_ENABLED:
            results["slack"] = send_slack(message)

        return {
            "success": True,
            "results": results,
            "message": "Test notification sent"
        }

    except Exception as e:
        log_error(logger, request, user.id, e, "Failed to send test notification")
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=settings.SERVICE_PORT)
