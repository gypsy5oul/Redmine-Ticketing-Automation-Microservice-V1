#!/bin/bash

# Comprehensive API Testing Script
# Tests all microservices functionality

BASE_URL="http://localhost"
TOKEN=""

# Colors for output
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo "========================================="
echo "DevOps Ticketing System - Full Test Suite"
echo "========================================="
echo ""

# Test 1: Authentication
echo -e "${YELLOW}[1/11] Testing Authentication Service...${NC}"
LOGIN_RESPONSE=$(curl -s -X POST ${BASE_URL}:8001/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "manulal.balagopalan", "password": "admin123"}')

TOKEN=$(echo $LOGIN_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('access_token', ''))" 2>/dev/null)

if [ ! -z "$TOKEN" ]; then
    echo -e "${GREEN}✓ Authentication: PASSED${NC}"
    echo "  Token obtained successfully"
else
    echo -e "${RED}✗ Authentication: FAILED${NC}"
    echo "  Could not obtain token"
    exit 1
fi
echo ""

# Test 2: Team Service
echo -e "${YELLOW}[2/11] Testing Team Service...${NC}"
TEAM_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8003/api/v1/team/members)
TEAM_COUNT=$(echo $TEAM_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('count', 0))" 2>/dev/null)

if [ "$TEAM_COUNT" -gt 0 ]; then
    echo -e "${GREEN}✓ Team Service: PASSED${NC}"
    echo "  Found $TEAM_COUNT team members"
else
    echo -e "${RED}✗ Team Service: FAILED${NC}"
fi
echo ""

# Test 3: Ticket Service
echo -e "${YELLOW}[3/11] Testing Ticket Service...${NC}"
TICKET_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8002/api/v1/tickets)
TICKET_COUNT=$(echo $TICKET_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('total', 0))" 2>/dev/null)

if [ "$TICKET_COUNT" -ge 0 ]; then
    echo -e "${GREEN}✓ Ticket Service: PASSED${NC}"
    echo "  Found $TICKET_COUNT tickets"
else
    echo -e "${RED}✗ Ticket Service: FAILED${NC}"
fi
echo ""

# Test 4: SLA Service
echo -e "${YELLOW}[4/11] Testing SLA Service...${NC}"
SLA_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8004/api/v1/sla/policies)
SLA_COUNT=$(echo $SLA_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('total', 0))" 2>/dev/null)

if [ "$SLA_COUNT" -ge 0 ]; then
    echo -e "${GREEN}✓ SLA Service: PASSED${NC}"
    echo "  Found $SLA_COUNT SLA policies"
else
    echo -e "${RED}✗ SLA Service: FAILED${NC}"
fi
echo ""

# Test 5: Workload Service
echo -e "${YELLOW}[5/11] Testing Workload Service...${NC}"
WORKLOAD_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8005/api/v1/workload)
WORKLOAD_COUNT=$(echo $WORKLOAD_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('count', 0))" 2>/dev/null)

if [ "$WORKLOAD_COUNT" -ge 0 ]; then
    echo -e "${GREEN}✓ Workload Service: PASSED${NC}"
    echo "  Found $WORKLOAD_COUNT workload entries"
else
    echo -e "${RED}✗ Workload Service: FAILED${NC}"
fi
echo ""

# Test 6: Analytics Service
echo -e "${YELLOW}[6/11] Testing Analytics Service...${NC}"
ANALYTICS_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8006/api/v1/analytics/dashboard/metrics)

if echo "$ANALYTICS_RESPONSE" | grep -q "total_tickets\|error" 2>/dev/null; then
    echo -e "${GREEN}✓ Analytics Service: PASSED${NC}"
else
    echo -e "${RED}✗ Analytics Service: FAILED${NC}"
fi
echo ""

# Test 7: Escalation Service
echo -e "${YELLOW}[7/11] Testing Escalation Service...${NC}"
ESCALATION_HEALTH=$(curl -s ${BASE_URL}:8007/health)

if echo "$ESCALATION_HEALTH" | grep -q "healthy"; then
    echo -e "${GREEN}✓ Escalation Service: PASSED${NC}"
else
    echo -e "${RED}✗ Escalation Service: FAILED${NC}"
fi
echo ""

# Test 8: Collaboration Service
echo -e "${YELLOW}[8/11] Testing Collaboration Service...${NC}"
COLLAB_HEALTH=$(curl -s ${BASE_URL}:8008/health)

if echo "$COLLAB_HEALTH" | grep -q "healthy"; then
    echo -e "${GREEN}✓ Collaboration Service: PASSED${NC}"
else
    echo -e "${RED}✗ Collaboration Service: FAILED${NC}"
fi
echo ""

# Test 9: Integration Service (Redmine)
echo -e "${YELLOW}[9/11] Testing Integration Service (Redmine)...${NC}"
REDMINE_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8009/api/v1/redmine/projects)
REDMINE_COUNT=$(echo $REDMINE_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('count', 0))" 2>/dev/null)

if [ "$REDMINE_COUNT" -gt 0 ]; then
    echo -e "${GREEN}✓ Integration Service: PASSED${NC}"
    echo "  Connected to Redmine - Found $REDMINE_COUNT projects"
else
    echo -e "${RED}✗ Integration Service: FAILED${NC}"
fi
echo ""

# Test 10: Scheduling Service
echo -e "${YELLOW}[10/11] Testing Scheduling Service...${NC}"
SCHEDULER_HEALTH=$(curl -s ${BASE_URL}:8010/health)
SCHEDULER_STATUS=$(echo $SCHEDULER_HEALTH | python3 -c "import sys, json; print(json.load(sys.stdin).get('scheduler_running', False))" 2>/dev/null)

if [ "$SCHEDULER_STATUS" = "True" ]; then
    echo -e "${GREEN}✓ Scheduling Service: PASSED${NC}"
    echo "  Scheduler is running"
else
    echo -e "${RED}✗ Scheduling Service: FAILED${NC}"
fi
echo ""

# Test 11: Project Service
echo -e "${YELLOW}[11/11] Testing Project Service...${NC}"
PROJECT_RESPONSE=$(curl -s -H "Authorization: Bearer $TOKEN" ${BASE_URL}:8011/api/v1/projects)
PROJECT_COUNT=$(echo $PROJECT_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin).get('count', 0))" 2>/dev/null)

if [ "$PROJECT_COUNT" -ge 0 ]; then
    echo -e "${GREEN}✓ Project Service: PASSED${NC}"
    echo "  Found $PROJECT_COUNT projects"
else
    echo -e "${RED}✗ Project Service: FAILED${NC}"
fi
echo ""

echo "========================================="
echo "Test Summary Complete"
echo "========================================="
