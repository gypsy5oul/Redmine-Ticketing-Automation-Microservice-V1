#!/bin/bash

echo "=========================================="
echo "Konga & Kong Verification"
echo "=========================================="
echo ""

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

# Check Kong Database
echo -n "1. Kong Database (PostgreSQL): "
if docker ps | grep -q kong-database; then
    VERSION=$(docker exec kong-database psql -U kong -c "SELECT version();" 2>/dev/null | grep PostgreSQL | awk '{print $2}')
    echo -e "${GREEN}✓ Running (PostgreSQL $VERSION)${NC}"
else
    echo -e "${RED}✗ Not running${NC}"
fi

# Check Kong
echo -n "2. Kong Gateway: "
if curl -s http://localhost:8444/status > /dev/null 2>&1; then
    echo -e "${GREEN}✓ Running${NC}"
else
    echo -e "${RED}✗ Not accessible${NC}"
fi

# Check Konga
echo -n "3. Konga UI: "
if docker ps | grep -q konga-ui; then
    if curl -s http://localhost:1337 > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Running and accessible${NC}"
    else
        echo -e "${YELLOW}⚠ Running but not accessible yet (may still be starting)${NC}"
    fi
else
    echo -e "${RED}✗ Not running${NC}"
fi

# Check Konga Database
echo -n "4. Konga Database: "
KONGA_DB=$(docker exec kong-database psql -U kong -c "\l" 2>/dev/null | grep konga || echo "")
if [ -n "$KONGA_DB" ]; then
    echo -e "${GREEN}✓ Exists${NC}"
else
    echo -e "${YELLOW}⚠ Not found (will be created on first start)${NC}"
fi

# Check Konga Logs
echo ""
echo "5. Konga Logs (last 10 lines):"
echo "---"
docker logs konga-ui --tail 10 2>&1 || echo "Cannot access Konga logs"
echo "---"

echo ""
echo "=========================================="
echo "Access URLs:"
echo "=========================================="
SERVER_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || echo "YOUR_SERVER_IP")
echo "Konga UI:        http://$SERVER_IP:1337"
echo "Kong Admin API:  http://$SERVER_IP:8444"
echo "Kong Proxy:      http://$SERVER_IP:8000"
echo ""

# Quick connectivity test
echo "=========================================="
echo "Quick Connectivity Test:"
echo "=========================================="
echo -n "Kong Admin API: "
curl -s -o /dev/null -w "%{http_code}" http://localhost:8444/status

echo ""
echo -n "Konga UI: "
curl -s -o /dev/null -w "%{http_code}" http://localhost:1337

echo ""
echo ""
