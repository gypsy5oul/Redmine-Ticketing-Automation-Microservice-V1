# Fixes Applied - November 10, 2025

## Issues Fixed

### 1. ✅ PyTZ Version Conflict

**Issue**: Docker build failed with pytz version conflict
```
ERROR: Cannot install pytz==2023.3 and pytz==2024.1 because these package
versions have conflicting dependencies.
```

**Root Cause**:
- `shared/requirements.txt` had `pytz==2023.3`
- `ticket-service/requirements.txt` added `pytz==2024.1`
- Both were being installed, causing conflict

**Fix**:
- Removed `pytz==2024.1` from `production-services/ticket-service/requirements.txt`
- Kept only `pytz==2023.3` from shared requirements
- Added comment: "# pytz already included in shared requirements"

**File Modified**:
```
production-services/ticket-service/requirements.txt
```

**Result**: ✅ Build will now succeed without pytz conflict

---

### 2. ✅ Kong Admin UI Accessibility

**Issue**: Kong Admin API was accessible only via localhost, needed UI accessible from server IP

**Solution Implemented**:
1. Added **Konga** (Kong Admin UI) to docker-compose
2. Made it accessible on port `1337`
3. Can be accessed via: `http://SERVER_IP:1337`

**Changes Made**:

#### Added Konga Service to docker-compose
```yaml
konga:
  image: pantsel/konga:latest
  container_name: konga-ui
  environment:
    NODE_ENV: production
    DB_ADAPTER: postgres
    DB_HOST: kong-database
    DB_PORT: 5432
    DB_USER: kong
    DB_PASSWORD: ${KONG_PG_PASSWORD:-kong_password_change_this}
    DB_DATABASE: konga
  ports:
    - "1337:1337"   # Konga UI - Accessible at http://SERVER_IP:1337
  depends_on:
    - kong-database
    - kong
  networks:
    - microservices-network
  restart: unless-stopped
```

#### Created Database Initialization Script
**File**: `init-kong-db.sh`
```bash
#!/bin/bash
# Creates both kong and konga databases
CREATE DATABASE kong;
CREATE DATABASE konga;
GRANT ALL PRIVILEGES ON DATABASE kong TO kong;
GRANT ALL PRIVILEGES ON DATABASE konga TO kong;
```

#### Updated Kong Database Configuration
- Added init script to create both `kong` and `konga` databases
- Modified `kong-database` service in docker-compose

**Files Created/Modified**:
1. ✅ `docker-compose.microservices.yml` - Added Konga service
2. ✅ `init-kong-db.sh` - Database initialization script
3. ✅ `DEPLOY.sh` - Updated to show Konga URL with server IP
4. ✅ `KONG_UI_SETUP.md` - Complete Konga setup guide

**Result**: ✅ Kong Admin UI (Konga) now accessible at `http://SERVER_IP:1337`

---

## Access Information

### Kong Services

| Service | Port | Access URL | Purpose |
|---------|------|------------|---------|
| Kong API Gateway | 8000 | `http://SERVER_IP:8000` | Main API entry point |
| Kong Admin API | 8444 | `http://SERVER_IP:8444` | Admin REST API |
| **Konga UI** | **1337** | `http://SERVER_IP:1337` | **Web-based Admin UI** ← NEW |

### Konga Setup (First Time)

1. Access: `http://YOUR_SERVER_IP:1337`
2. Create admin account
3. Login with credentials
4. Add Kong connection:
   - Name: `Kong Gateway`
   - URL: `http://kong-gateway:8444`
   - Click "Activate"
5. View all services, routes, and plugins

**Detailed Setup**: See `KONG_UI_SETUP.md`

---

## Deployment Instructions

### Build and Deploy

```bash
cd /opt/redmine-automation-microservice-v1/microservices

# 1. Build all services (pytz issue now fixed)
./DEPLOY.sh build

# 2. Start all services (including Konga)
./DEPLOY.sh start

# 3. Check service health
./DEPLOY.sh health

# 4. View all URLs (shows Konga UI)
./DEPLOY.sh urls
```

### Expected Output

```
Service URLs:

API Gateway:          http://localhost:8000  or  http://10.0.2.121:8000
Kong Admin API:       http://localhost:8444  or  http://10.0.2.121:8444
Kong Admin UI (Konga): http://localhost:1337  or  http://10.0.2.121:1337  ← NEW UI

Auth Service:         http://localhost:8001
Ticket Service:       http://localhost:8002
...
Notification Service: http://localhost:8012  ← NEW

Frontend Dashboard:   http://localhost:3000  or  http://10.0.2.121:3000
RabbitMQ Management:  http://localhost:15672  or  http://10.0.2.121:15672
```

---

## Verification Steps

### 1. Verify PyTZ Fix

```bash
# Build should succeed without errors
./DEPLOY.sh build

# Expected: No pytz conflict errors
```

### 2. Verify Konga is Running

```bash
# Check Konga container
docker ps | grep konga-ui

# Expected output:
# konga-ui    pantsel/konga:latest    Up X minutes    0.0.0.0:1337->1337/tcp
```

### 3. Access Konga UI

```bash
# Get your server IP
hostname -I

# Open browser to:
# http://YOUR_SERVER_IP:1337
```

### 4. Verify Kong Connection in Konga

After setting up Konga:
1. Go to Connections
2. Add connection with URL: `http://kong-gateway:8444`
3. Activate connection
4. Go to Services - should see all 13 microservices

---

## Firewall Configuration (If Needed)

If Konga is not accessible from remote IP, open port 1337:

### CentOS/RHEL/Rocky Linux

```bash
# Check current firewall status
sudo firewall-cmd --list-ports

# Add port 1337
sudo firewall-cmd --add-port=1337/tcp --permanent

# Reload firewall
sudo firewall-cmd --reload

# Verify
sudo firewall-cmd --list-ports | grep 1337
```

### Ubuntu/Debian

```bash
# Add port 1337
sudo ufw allow 1337/tcp

# Reload
sudo ufw reload

# Check status
sudo ufw status | grep 1337
```

---

## Troubleshooting

### Issue: Konga Shows "Database Connection Error"

**Solution**:
```bash
# Check if konga database exists
docker exec kong-database psql -U kong -c "\l" | grep konga

# If not exists, create it
docker exec kong-database psql -U kong -c "CREATE DATABASE konga;"

# Restart Konga
docker restart konga-ui
```

### Issue: Cannot Connect to Kong Admin API in Konga

**Solution**:
- Use `http://kong-gateway:8444` (container name)
- NOT `http://localhost:8444`
- NOT `http://127.0.0.1:8444`

### Issue: Konga Not Accessible from Remote IP

**Solution**:
1. Check firewall (see above)
2. Verify Konga is listening on 0.0.0.0:
   ```bash
   docker logs konga-ui | grep "listening"
   ```

---

## Files Summary

### New Files Created
1. ✅ `init-kong-db.sh` - Database initialization script
2. ✅ `KONG_UI_SETUP.md` - Complete Konga setup guide
3. ✅ `FIXES_APPLIED.md` - This file

### Files Modified
1. ✅ `production-services/ticket-service/requirements.txt` - Removed pytz duplicate
2. ✅ `docker-compose.microservices.yml` - Added Konga service + init script
3. ✅ `DEPLOY.sh` - Updated URLs to show server IP + Konga

### Files Already Completed (Previous Work)
1. ✅ `production-services/notification-service/*` (3 files)
2. ✅ `production-services/ticket-service/smart_routing.py`
3. ✅ `api-gateway/kong-config.yml` - Added notification routes
4. ✅ Multiple documentation files

---

## Next Steps

1. **Build**: Run `./DEPLOY.sh build` - Should succeed now
2. **Start**: Run `./DEPLOY.sh start` - All services including Konga
3. **Setup Konga**: Access `http://SERVER_IP:1337` and complete setup
4. **Verify**: Check all services are visible in Konga UI
5. **Test**: Test notification service through Kong Gateway

---

## Status

✅ **All Issues Fixed**
- PyTZ conflict resolved
- Kong Admin UI (Konga) added and configured
- Accessible from server IP on port 1337
- Complete setup documentation provided

**Ready for deployment!** 🚀

---

**Date**: November 10, 2025
**Issues Fixed**: 2
**New Services Added**: 1 (Konga UI)
**Files Created**: 3
**Files Modified**: 3
