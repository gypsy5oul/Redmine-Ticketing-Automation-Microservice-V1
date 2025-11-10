#!/usr/bin/env python3
"""
Smart Routing Module - Multi-factor intelligent ticket assignment

Features:
- 40% Skill matching (exact + related skills)
- 20% Timezone awareness (working hours)
- 20% Workload balancing (current capacity)
- 20% Historical performance (SLA compliance, resolution time)

Source: /backend/app/services/ml_service.py:45-256
"""

from typing import Dict, List, Tuple, Optional
from datetime import datetime, timedelta, timezone as tz
from sqlalchemy.orm import Session
from loguru import logger
import pytz

from shared.models.ticket import TicketHistory, TicketStatus, TicketCategory
from shared.models.team import TeamMember, Skill
from shared.models.schedule import ShiftAssignment, MemberLeave, LeaveStatus

# Related skills mapping for partial matching
RELATED_SKILLS = {
    'kubernetes': ['docker', 'container', 'orchestration', 'helm', 'k8s'],
    'database': ['sql', 'postgres', 'mysql', 'mongodb', 'postgresql', 'mariadb'],
    'cicd': ['gitlab', 'jenkins', 'github actions', 'github', 'ci/cd', 'devops'],
    'messaging': ['rabbitmq', 'kafka', 'redis', 'message queue', 'mq'],
    'network': ['networking', 'firewall', 'dns', 'tcp', 'ip', 'vpn'],
    'storage': ['ceph', 'nfs', 's3', 'object storage', 'block storage'],
    'application': ['app', 'application', 'software', 'code'],
    'security': ['sec', 'security', 'auth', 'authentication', 'authorization', 'ssl', 'tls']
}


def calculate_skill_match_score(member: TeamMember, category: str) -> float:
    """
    Calculate skill match score (0-1)

    Returns:
        1.0 = Expert exact match
        0.9 = Advanced exact match
        0.8 = Intermediate exact match
        0.6 = Related skill match
        0.3 = No match (default)
    """
    if not category:
        return 0.5

    # Get member's skills
    member_skills = {}
    for skill in member.skills:
        member_skills[skill.name.lower()] = skill.proficiency_level

    category_lower = category.lower()

    # Check for exact match
    if category_lower in member_skills:
        proficiency = member_skills[category_lower]

        # Map proficiency to score
        proficiency_scores = {
            'EXPERT': 1.0,
            'ADVANCED': 0.9,
            'INTERMEDIATE': 0.8,
            'BEGINNER': 0.6
        }

        return proficiency_scores.get(proficiency.value if hasattr(proficiency, 'value') else str(proficiency), 0.7)

    # Check for related skills
    if category_lower in RELATED_SKILLS:
        best_score = 0.3

        for related in RELATED_SKILLS[category_lower]:
            if related in member_skills:
                proficiency = member_skills[related]

                # Related skills get slightly lower scores
                if proficiency.value == 'EXPERT':
                    best_score = max(best_score, 0.7)
                elif proficiency.value == 'ADVANCED':
                    best_score = max(best_score, 0.6)
                else:
                    best_score = max(best_score, 0.5)

        return best_score

    return 0.3  # Default low score for no match


def calculate_timezone_score(member: TeamMember, ticket: Dict = None) -> float:
    """
    Calculate timezone compatibility score (0-1)

    Returns:
        1.0 = Within working hours
        0.8 = Within 2 hours of work start
        0.6 = Within 4 hours of work start
        0.4 = Within 8 hours of work start
        0.2 = More than 8 hours from work start
    """
    try:
        if not member.timezone:
            return 0.5  # Neutral if timezone not set

        # Get member's current time
        member_tz = pytz.timezone(member.timezone)
        member_time = datetime.now(member_tz)
        member_hour = member_time.hour

        # Check if within working hours
        work_start = member.work_start_hour if member.work_start_hour is not None else 9
        work_end = member.work_end_hour if member.work_end_hour is not None else 17

        if work_start <= member_hour < work_end:
            return 1.0  # Perfect - within working hours

        # Calculate hours until work start
        if member_hour < work_start:
            hours_until_work = work_start - member_hour
        else:
            hours_until_work = (24 - member_hour) + work_start

        # Score decreases as hours increase
        if hours_until_work <= 2:
            return 0.8
        elif hours_until_work <= 4:
            return 0.6
        elif hours_until_work <= 8:
            return 0.4
        else:
            return 0.2

    except Exception as e:
        logger.debug(f"Timezone calculation error: {e}")
        return 0.5


def calculate_workload_score(member: TeamMember, db: Session) -> float:
    """
    Calculate workload availability score (0-1)

    Returns:
        1.0 = No current tickets (completely available)
        0.0 = At capacity
        Linear scaling between 0 and max_tickets
    """
    try:
        # Get current workload
        current_tickets = db.query(TicketHistory).filter(
            TicketHistory.assigned_to_id == member.id,
            TicketHistory.status.in_([TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS])
        ).count()

        # Calculate availability
        if current_tickets >= member.max_tickets:
            return 0.0  # At capacity
        elif current_tickets == 0:
            return 1.0  # Completely available

        # Linear scaling
        utilization = current_tickets / member.max_tickets
        return 1.0 - utilization

    except Exception as e:
        logger.error(f"Workload calculation error: {e}")
        return 0.5


def calculate_performance_score(member: TeamMember, category: str, db: Session) -> float:
    """
    Calculate historical performance score for this category (0-1)

    Based on:
    - SLA compliance rate (60% weight)
    - Average resolution time (40% weight)

    Returns:
        Score between 0 and 1
    """
    try:
        # Normalize category to Enum for DB comparison
        category_enum: Optional[TicketCategory] = None

        if isinstance(category, TicketCategory):
            category_enum = category
        elif category:
            normalized = str(category).lower()
            try:
                category_enum = TicketCategory(normalized)
            except ValueError:
                logger.debug(f"Unknown category '{category}' for performance score")

        # Build filters
        filters = [
            TicketHistory.assigned_to_id == member.id,
            TicketHistory.resolved_at.isnot(None),
            TicketHistory.created_at >= datetime.now(tz.utc) - timedelta(days=30),
        ]

        if category_enum:
            filters.append(TicketHistory.category == category_enum)

        # Get recent tickets
        recent_tickets = db.query(TicketHistory).filter(*filters).all()

        if not recent_tickets:
            return 0.5  # Neutral for no history

        # Calculate SLA compliance rate
        total = len(recent_tickets)
        sla_met = sum(1 for t in recent_tickets if not t.sla_breached)
        sla_rate = sla_met / total if total > 0 else 0.5

        # Calculate average resolution time
        resolution_times = [
            t.actual_resolution_hours for t in recent_tickets
            if t.actual_resolution_hours is not None
        ]

        if resolution_times:
            avg_resolution_hours = sum(resolution_times) / len(resolution_times)

            # Normalize resolution time (lower is better)
            # Assume 4 hours is excellent, 8 hours is average, 12+ is poor
            if avg_resolution_hours <= 4:
                resolution_score = 1.0
            elif avg_resolution_hours <= 8:
                resolution_score = 0.7
            elif avg_resolution_hours <= 12:
                resolution_score = 0.5
            else:
                resolution_score = 0.3
        else:
            resolution_score = 0.5

        # Combined score (SLA rate weighted more heavily)
        return (sla_rate * 0.6) + (resolution_score * 0.4)

    except Exception as e:
        logger.error(f"Performance calculation error: {e}")
        return 0.5


def check_availability(member: TeamMember, db: Session, ticket_date: datetime = None) -> Tuple[bool, Optional[str]]:
    """
    Check if member is available (not on leave, on shift)

    Returns:
        (is_available, reason_if_not)
    """
    if not member.active:
        return False, "Member is inactive"

    check_date = ticket_date or datetime.now(tz.utc)

    # Check if member is on leave
    leaves = db.query(MemberLeave).filter(
        MemberLeave.team_member_id == member.id,
        MemberLeave.status == LeaveStatus.APPROVED,
        MemberLeave.start_date <= check_date.date(),
        MemberLeave.end_date >= check_date.date()
    ).first()

    if leaves:
        return False, f"On {leaves.leave_type.value} leave"

    # Check if member has a shift for today
    day_of_week = check_date.strftime('%A').upper()  # MONDAY, TUESDAY, etc.

    shift = db.query(ShiftAssignment).filter(
        ShiftAssignment.team_member_id == member.id,
        ShiftAssignment.day_of_week == day_of_week,
        ShiftAssignment.is_active == True
    ).first()

    # If no shift configured, assume available (backward compatibility)
    if not shift:
        return True, None

    # Check if current time is within shift hours
    try:
        if member.timezone:
            member_tz = pytz.timezone(member.timezone)
            member_time = check_date.astimezone(member_tz)
        else:
            member_time = check_date

        current_hour = member_time.hour

        if shift.start_hour <= current_hour < shift.end_hour:
            return True, None
        else:
            return False, f"Off shift (shift: {shift.start_hour:02d}:00-{shift.end_hour:02d}:00)"

    except Exception as e:
        logger.error(f"Shift check error: {e}")
        return True, None  # Default to available if check fails


def smart_route_ticket(
    ticket: TicketHistory,
    available_members: List[TeamMember],
    db: Session,
    ticket_category: Optional[str] = None
) -> Tuple[Optional[TeamMember], float, List[str]]:
    """
    Smart routing with ML-based multi-factor scoring

    Factors:
    - 40% Skill matching
    - 20% Timezone awareness
    - 20% Workload balance
    - 20% Historical performance

    Returns:
        (best_assignee, confidence_score, reasons)
    """
    if not available_members:
        return None, 0.0, ["No available members"]

    scores = {}
    availability_issues = {}

    for member in available_members:
        # First check availability (leave, shifts)
        is_available, reason = check_availability(member, db)

        if not is_available:
            availability_issues[member.id] = reason
            continue

        # Calculate multi-factor scores
        skill_score = calculate_skill_match_score(member, ticket_category or ticket.category.value if ticket.category else "")
        timezone_score = calculate_timezone_score(member)
        workload_score = calculate_workload_score(member, db)
        performance_score = calculate_performance_score(member, ticket_category or ticket.category.value if ticket.category else "", db)

        # Weighted combination
        combined_score = (
            skill_score * 0.40 +
            timezone_score * 0.20 +
            workload_score * 0.20 +
            performance_score * 0.20
        )

        scores[member.id] = {
            'score': combined_score,
            'member': member,
            'breakdown': {
                'skill': skill_score,
                'timezone': timezone_score,
                'workload': workload_score,
                'performance': performance_score
            }
        }

    if not scores:
        # All members unavailable
        reasons = [f"All members unavailable: {', '.join(availability_issues.values())}"]
        return None, 0.0, reasons

    # Get best assignee
    best_id = max(scores.keys(), key=lambda k: scores[k]['score'])
    best = scores[best_id]

    # Generate reasons
    breakdown = best['breakdown']
    reasons = []

    if breakdown['skill'] >= 0.8:
        reasons.append(f"Strong skill match ({breakdown['skill']:.0%})")
    elif breakdown['skill'] >= 0.5:
        reasons.append(f"Moderate skill match ({breakdown['skill']:.0%})")

    if breakdown['timezone'] >= 0.8:
        reasons.append("Currently working")
    elif breakdown['timezone'] >= 0.5:
        reasons.append("Within working hours soon")

    if breakdown['workload'] >= 0.7:
        reasons.append("Low current workload")
    elif breakdown['workload'] >= 0.4:
        reasons.append("Moderate workload")

    if breakdown['performance'] >= 0.7:
        reasons.append("Excellent track record")
    elif breakdown['performance'] >= 0.5:
        reasons.append("Good performance history")

    if not reasons:
        reasons.append("Best available option")

    logger.info(
        f"Smart routing: {best['member'].name} "
        f"(score: {best['score']:.2f}, "
        f"skill: {breakdown['skill']:.2f}, "
        f"tz: {breakdown['timezone']:.2f}, "
        f"wl: {breakdown['workload']:.2f}, "
        f"perf: {breakdown['performance']:.2f})"
    )

    return best['member'], best['score'], reasons


def rule_based_routing(
    ticket: TicketHistory,
    available_members: List[TeamMember],
    db: Session
) -> Tuple[Optional[TeamMember], float, List[str]]:
    """
    Fallback rule-based routing (simple workload balancing)
    Used when smart routing fails
    """
    if not available_members:
        return None, 0.0, ["No available members"]

    # Filter available members (not on leave, on shift)
    filtered_members = []
    for member in available_members:
        is_available, _ = check_availability(member, db)
        if is_available:
            filtered_members.append(member)

    if not filtered_members:
        return None, 0.0, ["No members available (all on leave or off shift)"]

    # Simple workload-based assignment
    member_workloads = []
    for member in filtered_members:
        current_tickets = db.query(TicketHistory).filter(
            TicketHistory.assigned_to_id == member.id,
            TicketHistory.status.in_([TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS])
        ).count()

        if current_tickets < member.max_tickets:
            utilization = current_tickets / member.max_tickets if member.max_tickets > 0 else 1.0
            member_workloads.append({
                'member': member,
                'current_tickets': current_tickets,
                'utilization': utilization
            })

    if not member_workloads:
        return None, 0.0, ["All members at capacity"]

    # Sort by utilization (lowest first)
    member_workloads.sort(key=lambda x: x['utilization'])
    best = member_workloads[0]

    return best['member'], 0.5, [f"Lowest workload ({best['current_tickets']}/{best['member'].max_tickets})"]
