#!/bin/bash
set -e

echo "=========================================="
echo "Fixing Konga UI - PostgreSQL Downgrade"
echo "=========================================="
echo ""

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo -e "${YELLOW}Step 1: Stopping Kong services...${NC}"
docker-compose -f docker-compose.microservices.yml stop konga kong kong-migrations kong-database 2>/dev/null || true
echo -e "${GREEN}✓ Stopped${NC}"
echo ""

echo -e "${YELLOW}Step 2: Removing old Kong database container and volume...${NC}"
docker-compose -f docker-compose.microservices.yml rm -f kong-database 2>/dev/null || true
docker volume rm microservices_kong_data 2>/dev/null || echo "Volume already removed or doesn't exist"
echo -e "${GREEN}✓ Cleaned up${NC}"
echo ""

echo -e "${YELLOW}Step 3: Starting PostgreSQL 13 for Kong...${NC}"
docker-compose -f docker-compose.microservices.yml up -d kong-database
echo "Waiting for PostgreSQL to be healthy..."
sleep 10
echo -e "${GREEN}✓ PostgreSQL 13 started${NC}"
echo ""

echo -e "${YELLOW}Step 4: Running Kong migrations...${NC}"
docker-compose -f docker-compose.microservices.yml up -d kong-migrations
sleep 5
echo -e "${GREEN}✓ Migrations complete${NC}"
echo ""

echo -e "${YELLOW}Step 5: Starting Kong Gateway...${NC}"
docker-compose -f docker-compose.microservices.yml up -d kong
echo "Waiting for Kong to be ready..."
sleep 10
echo -e "${GREEN}✓ Kong started${NC}"
echo ""

echo -e "${YELLOW}Step 6: Starting Konga UI...${NC}"
docker-compose -f docker-compose.microservices.yml up -d konga
echo "Waiting for Konga to initialize..."
sleep 15
echo -e "${GREEN}✓ Konga started${NC}"
echo ""

echo "=========================================="
echo -e "${GREEN}✅ Konga UI Fix Complete!${NC}"
echo "=========================================="
echo ""
echo "Access Konga at: http://$(hostname -I | awk '{print $1}'):1337"
echo ""
echo "First-time setup:"
echo "1. Open http://YOUR_SERVER_IP:1337 in browser"
echo "2. Create admin account"
echo "3. Login"
echo "4. Add Kong connection:"
echo "   - Name: Kong Gateway"
echo "   - Kong Admin URL: http://kong-gateway:8444"
echo "5. Activate connection"
echo ""
echo "Kong Admin API: http://$(hostname -I | awk '{print $1}'):8444"
echo "Kong Proxy: http://$(hostname -I | awk '{print $1}'):8000"
echo ""
